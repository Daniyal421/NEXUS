"""User-defined routines: triggers → (condition) → actions.

Safety model: a routine's tool actions are listed in full when it is created;
creating it is a level-2 action the user must approve, and that approval
covers exactly those tools (never level 3) when the routine later runs in the
background. Every routine is inspectable, pausable, editable and deletable,
and every run is recorded.
"""

from __future__ import annotations

import asyncio
import logging
import re
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from nexus.ai.provider import ToolCall
from nexus.core import process
from nexus.core.events import Event, current_trace, new_trace_id
from nexus.security.policy import RiskLevel
from nexus.tools.base import ToolContext

if TYPE_CHECKING:
    from nexus.app.services import Services
    from nexus.core.orchestrator import Orchestrator

log = logging.getLogger("nexus.automation")

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


class Trigger(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["time", "interval", "once", "event", "phrase", "file_change", "service_down"]
    at: str | None = Field(None, description="time: HH:MM; once: ISO datetime 'YYYY-MM-DDTHH:MM'")
    days: list[Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]] = Field(default_factory=list)
    every_minutes: float | None = Field(None, ge=1, le=10080)
    event: str | None = Field(None, description="Event type pattern, e.g. 'task.updated' or 'desktop.openwindow'")
    contains: str | None = Field(None, description="Only fire when the event payload text contains this")
    phrase: str | None = None
    path: str | None = None
    url: str | None = None
    process_name: str | None = None
    systemd_user_unit: str | None = None

    @model_validator(mode="after")
    def _check(self) -> "Trigger":
        need = {"time": "at", "once": "at", "interval": "every_minutes", "event": "event", "phrase": "phrase", "file_change": "path"}
        field = need.get(self.type)
        if field and getattr(self, field) in (None, ""):
            raise ValueError(f"{self.type} trigger needs '{field}'")
        if self.type == "time" and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", self.at or ""):
            raise ValueError("time trigger 'at' must be HH:MM")
        if self.type == "once":
            datetime.fromisoformat(self.at or "")
        if self.type == "service_down" and not (self.url or self.process_name or self.systemd_user_unit):
            raise ValueError("service_down needs url, process_name or systemd_user_unit")
        return self


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tool: str | None = None
    arguments: dict[str, Any] = Field(default_factory=dict)
    notify: str | None = Field(None, description="Show a notification with this text")
    say: str | None = Field(None, description="Speak this text")
    prompt: str | None = Field(None, description="Ask NEXUS to handle this request (runs only when idle)")

    @model_validator(mode="after")
    def _one(self) -> "Action":
        if sum(x is not None for x in (self.tool, self.notify, self.say, self.prompt)) != 1:
            raise ValueError("each action needs exactly one of tool, notify, say, prompt")
        return self


class Routine(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    description: str = ""
    trigger: Trigger
    actions: list[Action] = Field(min_length=1, max_length=10)
    notify_result: bool = False

    def summary(self) -> str:
        t = self.trigger
        # lambdas: only the matching trigger is formatted (every_minutes is None for the others)
        when = {
            "time": lambda: f"at {t.at}" + (f" on {','.join(t.days)}" if t.days else " daily"),
            "interval": lambda: f"every {t.every_minutes:g} min",
            "once": lambda: f"once at {t.at}",
            "event": lambda: f"on {t.event}" + (f" containing {t.contains!r}" if t.contains else ""),
            "phrase": lambda: f"when you say {t.phrase!r}",
            "file_change": lambda: f"when {t.path} changes",
            "service_down": lambda: f"when {t.url or t.process_name or t.systemd_user_unit} goes down",
        }[t.type]()

        def act(a: Action) -> str:
            if a.tool:
                args = ", ".join(f"{k}={v!r}" for k, v in a.arguments.items())
                return f"{a.tool}({args})" if args else a.tool
            return f"say {a.say!r}" if a.say else f"notify {a.notify!r}" if a.notify else f"ask {a.prompt!r}"

        return f"{when} → " + ", ".join(act(a) for a in self.actions)


class AutomationEngine:
    def __init__(self, services: "Services") -> None:
        self.s = services
        self.orchestrator: "Orchestrator | None" = None
        self._task: asyncio.Task[None] | None = None
        self._unsubs: list[Any] = []
        self._file_mtimes: dict[int, float] = {}
        self._service_up: dict[int, bool] = {}
        self._running: set[int] = set()

    # ── persistence ─────────────────────────────────────────────────────
    async def list(self) -> list[dict[str, Any]]:
        rows = await self.s.store.call(self.s.store.query, "SELECT * FROM routines ORDER BY id")
        out = []
        for r in rows:
            try:
                routine = Routine.model_validate_json(r["definition"])
                r["summary"] = routine.summary()
                r["routine"] = routine.model_dump(exclude_none=True)
            except ValidationError:
                r["summary"] = "invalid definition"
            out.append(r)
        return out

    def validate_safety(self, routine: Routine) -> None:
        registry = self.orchestrator.registry if self.orchestrator else None
        for a in routine.actions:
            if a.tool:
                tool = registry.get(a.tool) if registry else None
                if tool is None:
                    raise ValueError(f"unknown tool {a.tool!r}")
                args = tool.Args.model_validate(a.arguments)
                if tool.assess(args, self.s).level >= RiskLevel.DESTRUCTIVE or tool.risk >= RiskLevel.DESTRUCTIVE:
                    raise ValueError(f"{a.tool} is a level-3 action and cannot run unattended")
                if a.tool in {"create_routine", "delete_routine", "set_routine_enabled"}:
                    raise ValueError("routines cannot create or modify routines")

    async def save(self, routine: Routine, *, created_by: str = "user", routine_id: int | None = None) -> int:
        self.validate_safety(routine)
        definition = routine.model_dump_json(exclude_none=True)
        if routine_id:
            await self.s.store.call(self.s.store.execute, "UPDATE routines SET name=?, definition=? WHERE id=?", (routine.name, definition, routine_id))
        else:
            cur = await self.s.store.call(self.s.store.execute, "INSERT INTO routines(name, definition, created_by) VALUES (?,?,?)", (routine.name, definition, created_by))
            routine_id = int(cur.lastrowid)
        await self._resubscribe()
        await self.s.bus.publish(Event("automation.changed", {"id": routine_id}))
        return routine_id

    async def set_enabled(self, routine_id: int, enabled: bool) -> bool:
        cur = await self.s.store.call(self.s.store.execute, "UPDATE routines SET enabled=? WHERE id=?", (int(enabled), routine_id))
        await self._resubscribe()
        await self.s.bus.publish(Event("automation.changed", {"id": routine_id}))
        return bool(cur.rowcount)

    async def delete(self, routine_id: int) -> bool:
        cur = await self.s.store.call(self.s.store.execute, "DELETE FROM routines WHERE id=?", (routine_id,))
        await self._resubscribe()
        await self.s.bus.publish(Event("automation.changed", {"id": routine_id}))
        return bool(cur.rowcount)

    async def runs(self, routine_id: int | None = None, limit: int = 30) -> list[dict[str, Any]]:
        if routine_id:
            return await self.s.store.call(self.s.store.query, "SELECT * FROM routine_runs WHERE routine_id=? ORDER BY id DESC LIMIT ?", (routine_id, limit))
        return await self.s.store.call(self.s.store.query, "SELECT r.*, t.name FROM routine_runs r JOIN routines t ON t.id=r.routine_id ORDER BY r.id DESC LIMIT ?", (limit,))

    async def _enabled(self) -> list[tuple[dict[str, Any], Routine]]:
        out = []
        for r in await self.s.store.call(self.s.store.query, "SELECT * FROM routines WHERE enabled=1"):
            try:
                out.append((r, Routine.model_validate_json(r["definition"])))
            except ValidationError:
                continue
        return out

    # ── lifecycle ───────────────────────────────────────────────────────
    async def start(self, orchestrator: "Orchestrator") -> None:
        self.orchestrator = orchestrator
        await self._resubscribe()
        self._task = asyncio.create_task(self._loop(), name="automation")

    async def stop(self) -> None:
        for u in self._unsubs:
            u()
        self._unsubs.clear()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _resubscribe(self) -> None:
        for u in self._unsubs:
            u()
        self._unsubs.clear()
        for row, routine in await self._enabled():
            if routine.trigger.type == "event":
                rid, needle = row["id"], (routine.trigger.contains or "").casefold()

                async def handler(e: Event, rid=rid, needle=needle) -> None:
                    if e.source == "automation":
                        return  # never trigger on our own events (no loops)
                    if needle and needle not in str(e.payload).casefold():
                        return
                    await self.run(rid)

                self._unsubs.append(self.s.bus.subscribe(routine.trigger.event, handler))

    async def _loop(self) -> None:
        while True:
            try:
                await self._tick(datetime.now())
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Automation tick failed")
            await asyncio.sleep(self.s.config.automation.tick_seconds)

    async def _tick(self, now: datetime) -> None:
        for row, routine in await self._enabled():
            t, rid = routine.trigger, row["id"]
            last = datetime.fromisoformat(row["last_run"]) if row["last_run"] else None
            due = False
            if t.type == "time":
                hh, mm = map(int, t.at.split(":"))  # type: ignore[union-attr]
                scheduled = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
                today_ok = not t.days or DAYS[now.weekday()] in t.days
                due = today_ok and now >= scheduled and (last is None or last < scheduled) and now - scheduled < timedelta(minutes=30)
            elif t.type == "interval":
                due = last is None or now - last >= timedelta(minutes=t.every_minutes or 60)
            elif t.type == "once":
                due = last is None and now >= datetime.fromisoformat(t.at)  # type: ignore[arg-type]
            elif t.type == "file_change":
                try:
                    path = self.s.policy.guard.resolve(t.path or "")
                    mtime = max((p.stat().st_mtime for p in [path, *path.rglob("*")] if p.exists()), default=0) if path.is_dir() else path.stat().st_mtime
                except (OSError, PermissionError):
                    continue
                previous = self._file_mtimes.get(rid)
                self._file_mtimes[rid] = mtime
                due = previous is not None and mtime > previous
            elif t.type == "service_down":
                up = await self._service_up_now(t)
                was = self._service_up.get(rid, True)
                self._service_up[rid] = up
                due = was and not up
            if due:
                await self.run(rid)
                if t.type == "once":
                    await self.set_enabled(rid, False)

    async def _service_up_now(self, t: Trigger) -> bool:
        if t.url:
            try:
                async with httpx.AsyncClient(timeout=5) as c:
                    return (await c.get(t.url)).status_code < 500
            except httpx.HTTPError:
                return False
        if t.process_name:
            r = await process.run(["pgrep", "-x", t.process_name], timeout=5)
            return r.ok
        if t.systemd_user_unit and shutil.which("systemctl"):
            r = await process.run(["systemctl", "--user", "is-active", "--", t.systemd_user_unit], timeout=5)
            return r.stdout.strip() == "active"
        return True

    # ── phrase triggers ─────────────────────────────────────────────────
    async def match_phrase(self, text: str) -> int | None:
        norm = re.sub(r"[^\w\s]", "", text.casefold()).strip()
        for row, routine in await self._enabled():
            if routine.trigger.type == "phrase":
                phrase = re.sub(r"[^\w\s]", "", (routine.trigger.phrase or "").casefold()).strip()
                if phrase and (norm == phrase or norm.endswith(" " + phrase) or norm.startswith(phrase + " ") and len(norm) - len(phrase) < 12):
                    return row["id"]
        return None

    # ── execution ───────────────────────────────────────────────────────
    async def run(self, routine_id: int, *, interactive: bool = False) -> tuple[bool, str]:
        if routine_id in self._running:
            return False, "already running"
        row = await self.s.store.call(self.s.store.one, "SELECT * FROM routines WHERE id=?", (routine_id,))
        if not row:
            return False, "no such routine"
        routine = Routine.model_validate_json(row["definition"])
        self._running.add(routine_id)
        token = current_trace.set(new_trace_id())
        results: list[str] = []
        ok = True
        try:
            preapproved = frozenset(a.tool for a in routine.actions if a.tool)
            ctx = ToolContext(services=self.s, interactive=interactive, preapproved=preapproved)
            for action in routine.actions:
                if action.tool:
                    assert self.orchestrator
                    res = await self.orchestrator.executor.execute(ToolCall(action.tool, action.arguments), ctx)
                    ok &= res.ok
                    results.append(f"{action.tool}: {res.summary[:150]}")
                elif action.notify and self.s.notifications:
                    await self.s.notifications.notify(routine.name, action.notify, source="automation")
                    results.append("notified")
                elif action.say:
                    await self.s.bus.publish(Event("voice.say", {"text": action.say}, source="automation"))
                    results.append("spoke")
                elif action.prompt and self.orchestrator:
                    if self.orchestrator.busy:
                        ok = False
                        results.append("skipped prompt: NEXUS busy")
                    else:
                        turn = await self.orchestrator.submit(action.prompt, modality="automation")
                        ok &= turn.ok
                        results.append(turn.text[:200])
        except Exception as exc:
            log.exception("Routine %s failed", routine.name)
            ok = False
            results.append(f"error: {exc}")
        finally:
            self._running.discard(routine_id)
            current_trace.reset(token)
        summary = "; ".join(results)
        await self.s.store.call(self.s.store.execute, "UPDATE routines SET last_run=? WHERE id=?", (datetime.now().isoformat(timespec="seconds"), routine_id))
        await self.s.store.call(self.s.store.execute, "INSERT INTO routine_runs(routine_id, ok, detail) VALUES (?,?,?)", (routine_id, int(ok), summary[:2000]))
        await self.s.bus.publish(Event("automation.run_completed", {"id": routine_id, "name": routine.name, "ok": ok, "summary": summary, "notify": routine.notify_result or not ok}, source="automation"))
        return ok, summary
