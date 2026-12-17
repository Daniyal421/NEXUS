"""What you're doing, for "what did I do today?", breaks and "welcome back".

Focus changes come from Hyprland; idle/away comes from the Quickshell front end
(ext-idle-notify, which respects idle inhibitors such as video players).
Stored locally (app + shortened window title) for `activity_retention_days`.
Private windows and password managers are recorded as the app only.
"""

from __future__ import annotations

import logging
import re
import time
from collections import defaultdict
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from nexus.core.events import Event
from nexus.security.secrets import contains_secret

if TYPE_CHECKING:
    from nexus.app.services import Services

log = logging.getLogger("nexus.companion")

_PRIVATE = re.compile(r"private browsing|incognito|keepass|bitwarden|1password|password|vault|\bbank", re.I)
_BROWSER_SUFFIX = re.compile(r"\s+[—–-]\s+(Zen Browser|Mozilla Firefox|Firefox|Chromium|Google Chrome|Brave)$")
MIN_SEGMENT = 5.0  # seconds; shorter flicks between windows aren't worth a row


def clean_title(app: str, title: str) -> str:
    if _PRIVATE.search(title) or _PRIVATE.search(app) or contains_secret(title):
        return ""
    return _BROWSER_SUFFIX.sub("", title).strip()[:120]


class ActivityTracker:
    def __init__(self, services: "Services") -> None:
        self.s = services
        self.app = ""
        self.title = ""
        self._seg_start = time.time()
        self.idle = False
        self.idle_known = False  # True once the front end reports idle state
        self.idle_since: float | None = None
        self.active_since = time.time()  # start of the current stretch without a break
        self.last_input = time.time()

    @property
    def cfg(self):
        return self.s.config.companion

    async def start(self) -> None:
        self.s.bus.subscribe("desktop.activewindow", self._on_focus)
        if self.cfg.activity_log:
            cutoff = time.time() - self.cfg.activity_retention_days * 86400
            await self.s.store.call(self.s.store.execute, "DELETE FROM activity WHERE started_at < ?", (cutoff,))

    async def _on_focus(self, e: Event) -> None:
        data = str(e.payload.get("data", ""))
        app, _, title = data.partition(",")
        if (app, title) == (self.app, self.title):
            return
        await self._close_segment()
        self.app, self.title = app, title
        self.last_input = time.time()

    async def _close_segment(self) -> None:
        now = time.time()
        start, self._seg_start = self._seg_start, now
        if not self.cfg.activity_log or not self.app or self.idle or now - start < MIN_SEGMENT:
            return
        await self.s.store.call(self.s.store.execute,
                                "INSERT INTO activity(started_at, ended_at, app, title) VALUES (?,?,?,?)",
                                (start, now, self.app[:60], clean_title(self.app, self.title)))

    async def tick(self) -> None:
        """Save long stretches in the same window as they go (and before shutdown)."""
        if not self.idle and time.time() - self._seg_start >= 300:
            await self._close_segment()

    async def stop(self) -> None:
        await self._close_segment()

    async def set_idle(self, idle: bool) -> float:
        """Called by the front end. Returns how long the user was away (when they come back)."""
        self.idle_known = True
        now = time.time()
        away = 0.0
        if idle and not self.idle:
            await self._close_segment()
            self.idle, self.idle_since = True, now
        elif not idle and self.idle:
            away = now - (self.idle_since or now)
            self.idle, self.idle_since = False, None
            self._seg_start = now
            if away >= 300:  # 5 min away counts as a break
                self.active_since = now
            self.last_input = now
        await self.s.bus.publish(Event("user.idle" if idle else "user.active", {"away_seconds": away}, source="activity"))
        return away

    def stretch_minutes(self) -> float:
        return 0.0 if self.idle else (time.time() - self.active_since) / 60

    async def recap(self, day: str = "today") -> dict:
        base = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        if day == "yesterday":
            base -= timedelta(days=1)
        start, end = base.timestamp(), (base + timedelta(days=1)).timestamp()
        rows = await self.s.store.call(self.s.store.query,
                                       "SELECT * FROM activity WHERE started_at >= ? AND started_at < ? ORDER BY started_at", (start, end))
        by_app: dict[str, float] = defaultdict(float)
        titles: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        for r in rows:
            d = r["ended_at"] - r["started_at"]
            by_app[r["app"]] += d
            if r["title"]:
                titles[r["app"]][r["title"]] += d
        top = sorted(by_app.items(), key=lambda kv: -kv[1])[:8]
        apps = []
        for app, secs in top:
            if secs < 60:
                continue
            things = [t for t, _ in sorted(titles[app].items(), key=lambda kv: -kv[1])[:3]]
            apps.append({"app": app, "minutes": round(secs / 60), "mostly": things})
        first = datetime.fromtimestamp(rows[0]["started_at"]).strftime("%H:%M") if rows else None
        last = datetime.fromtimestamp(rows[-1]["ended_at"]).strftime("%H:%M") if rows else None
        return {"day": day, "active_minutes": round(sum(by_app.values()) / 60), "first_seen": first, "last_seen": last, "apps": apps}
