"""Scheduled agent goals ("every weekday at 9, check my inbox for invoices and list them").

Only you can create one (the tool asks for approval every time and isn't available to agents or
routines), each is listed on the Agent page with a delete button, and a scheduled run is an ordinary
agent run: same approvals, same action log.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time as _time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from nexus.core.events import Event

if TYPE_CHECKING:
    from nexus.agent.engine import AgentEngine

log = logging.getLogger("nexus.agent.schedule")
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


@dataclass
class Schedule:
    goal: str
    kind: str  # once | daily | weekdays | weekly | hourly
    time: str = "09:00"  # HH:MM (once: YYYY-MM-DD HH:MM)
    day: str = ""  # weekly: mon..sun
    every_hours: int = 1  # hourly
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    next_run: float = 0.0
    last_run: float = 0.0
    enabled: bool = True
    created: float = field(default_factory=_time.time)

    def describe(self) -> str:
        when = {"once": f"once at {self.time}", "daily": f"every day at {self.time}",
                "weekdays": f"weekdays at {self.time}", "weekly": f"every {self.day.capitalize()} at {self.time}",
                "hourly": f"every {self.every_hours} h"}.get(self.kind, self.kind)
        return f"{when}: {self.goal}"


def next_time(s: Schedule, after: datetime) -> datetime | None:
    if s.kind == "once":
        at = datetime.strptime(s.time, "%Y-%m-%d %H:%M")
        return at if at > after else None
    if s.kind == "hourly":
        return after + timedelta(hours=max(1, s.every_hours))
    hh, mm = (int(x) for x in s.time.split(":"))
    cand = after.replace(hour=hh, minute=mm, second=0, microsecond=0)
    for _ in range(9):
        if cand > after and (s.kind == "daily" or (s.kind == "weekdays" and cand.weekday() < 5)
                             or (s.kind == "weekly" and DAYS[cand.weekday()] == s.day)):
            return cand
        cand += timedelta(days=1)
    return None


def validate(kind: str, at: str, day: str) -> str | None:
    try:
        if kind == "once":
            datetime.strptime(at, "%Y-%m-%d %H:%M")
        elif kind != "hourly":
            hh, mm = at.split(":")
            if not (0 <= int(hh) < 24 and 0 <= int(mm) < 60):
                raise ValueError
    except ValueError:
        return "time must be HH:MM (or 'YYYY-MM-DD HH:MM' for once)"
    if kind == "weekly" and day not in DAYS:
        return "day must be mon…sun"
    return None


class AgentScheduler:
    MAX = 10

    def __init__(self, engine: "AgentEngine") -> None:
        self.engine = engine
        self.path = Path(engine.s.config.paths.data_dir) / "agent_schedules.json"
        self.items: dict[str, Schedule] = {}
        self._task: asyncio.Task | None = None
        try:
            for raw in json.loads(self.path.read_text()):
                sch = Schedule(**raw)
                self.items[sch.id] = sch
        except (OSError, ValueError, TypeError):
            pass

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps([asdict(x) for x in self.items.values()], indent=1))

    async def _changed(self) -> None:
        self._save()
        await self.engine.s.bus.publish(Event("agent.schedules", {"items": self.snapshot()}, source="agent"))

    def snapshot(self) -> list[dict]:
        return [{**asdict(x), "text": x.describe()} for x in sorted(self.items.values(), key=lambda x: x.next_run)]

    async def add(self, goal: str, kind: str, at: str = "09:00", day: str = "", every_hours: int = 1) -> Schedule:
        if len(self.items) >= self.MAX:
            raise RuntimeError(f"there are already {self.MAX} scheduled agent tasks; remove one first")
        problem = validate(kind, at, day)
        if problem:
            raise ValueError(problem)
        sch = Schedule(goal=goal.strip()[:600], kind=kind, time=at, day=day, every_hours=every_hours)
        nxt = next_time(sch, datetime.now())
        if nxt is None:
            raise ValueError("that time has already passed")
        sch.next_run = nxt.timestamp()
        self.items[sch.id] = sch
        await self._changed()
        return sch

    async def remove(self, sid: str) -> bool:
        if self.items.pop(sid, None) is None:
            return False
        await self._changed()
        return True

    async def start(self) -> None:
        self._task = asyncio.create_task(self._loop(), name="agent-schedules")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()

    async def tick(self, now: float | None = None) -> list[str]:
        now = now or _time.time()
        started = []
        for sch in list(self.items.values()):
            if not sch.enabled or sch.next_run > now:
                continue
            nxt = next_time(sch, datetime.fromtimestamp(now))
            sch.last_run = now
            if now - sch.next_run < 3600:  # missed by over an hour (computer was off): skip, don't pile up
                try:
                    await self.engine.start(sch.goal, source=f"schedule:{sch.id}")
                    started.append(sch.id)
                except RuntimeError as exc:
                    log.info("Scheduled agent %s skipped: %s", sch.id, exc)
            if nxt is None:
                self.items.pop(sch.id, None)
            else:
                sch.next_run = nxt.timestamp()
        if started or any(x.last_run == now for x in self.items.values()):
            await self._changed()
        return started

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(30)
            try:
                await self.tick()
            except Exception:
                log.exception("agent schedule tick failed")
