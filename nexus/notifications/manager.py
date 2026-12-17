"""Notification engine: history, priority, quiet hours, mute, desktop + spoken delivery."""

from __future__ import annotations

import logging
import shutil
from datetime import datetime, time
from typing import TYPE_CHECKING, Any

from nexus.core import process
from nexus.core.events import Event, EventType
from nexus.security.secrets import contains_secret

if TYPE_CHECKING:
    from nexus.app.services import Services

log = logging.getLogger("nexus.notifications")

PRIORITIES = {"low": 0, "normal": 1, "high": 2, "critical": 3}
_URGENCY = {"low": "low", "normal": "normal", "high": "normal", "critical": "critical"}


def in_quiet_hours(start: str, end: str, now: time | None = None) -> bool:
    if not start or not end:
        return False
    now = now or datetime.now().time()
    s, e = time.fromisoformat(start), time.fromisoformat(end)
    return s <= now < e if s <= e else (now >= s or now < e)


class NotificationManager:
    def __init__(self, services: "Services") -> None:
        self.s = services

    @property
    def cfg(self):
        return self.s.config.notifications

    async def start(self) -> None:
        # Long-running task results become notifications automatically.
        self.s.bus.subscribe("automation.run_completed", self._on_routine)

    async def _on_routine(self, e: Event) -> None:
        p = e.payload
        if p.get("notify"):
            await self.notify(f"Routine: {p.get('name')}", p.get("summary", ""), priority="normal" if p.get("ok") else "high", source="automation")

    async def notify(self, title: str, body: str = "", *, priority: str = "normal", source: str = "nexus", speak: bool | None = None) -> dict[str, Any]:
        priority = priority if priority in PRIORITIES else "normal"
        if contains_secret(title + " " + body):
            body = "[content withheld: looked like a secret]"
        cur = await self.s.store.call(
            self.s.store.execute,
            "INSERT INTO notifications(title, body, priority, source) VALUES (?,?,?,?)",
            (title[:200], body[:2000], priority, source),
        )
        record = {"id": cur.lastrowid, "title": title, "body": body, "priority": priority, "source": source}

        suppressed = (
            not self.cfg.enabled
            or PRIORITIES[priority] < PRIORITIES[self.cfg.min_priority]
            or (self.cfg.muted and priority != "critical")
            or (in_quiet_hours(self.cfg.quiet_hours_start, self.cfg.quiet_hours_end) and priority != "critical")
        )
        record["delivered"] = not suppressed
        await self.s.bus.publish(Event(EventType.NOTIFICATION, record, source="notifications"))
        if suppressed:
            return record

        await self.s.store.call(self.s.store.execute, "UPDATE notifications SET delivered=1 WHERE id=?", (record["id"],))
        await self.s.bus.publish(Event("notification.shown", record, source="notifications"))
        if self.cfg.desktop and shutil.which("notify-send"):
            await process.run(
                ["notify-send", "--app-name=NEXUS", f"--urgency={_URGENCY[priority]}", "--", title, body], timeout=5
            )
        if speak if speak is not None else self.cfg.spoken:
            await self.s.bus.publish(Event("voice.say", {"text": f"{title}. {body}"}, source="notifications"))
        return record

    async def history(self, limit: int = 50, include_dismissed: bool = True) -> list[dict[str, Any]]:
        sql = "SELECT * FROM notifications" + ("" if include_dismissed else " WHERE dismissed=0") + " ORDER BY id DESC LIMIT ?"
        return await self.s.store.call(self.s.store.query, sql, (limit,))

    async def dismiss(self, notification_id: int | None = None) -> None:
        if notification_id is None:
            await self.s.store.call(self.s.store.execute, "UPDATE notifications SET dismissed=1")
        else:
            await self.s.store.call(self.s.store.execute, "UPDATE notifications SET dismissed=1 WHERE id=?", (notification_id,))
        await self.s.bus.publish(Event("notification.dismissed", {"id": notification_id}))
