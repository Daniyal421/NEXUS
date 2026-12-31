"""The lock screen: noticing it, what you were doing when you left, and the line under its clock.

NEXUS looks for a running screen locker (hyprlock, swaylock, gtklock, KDE's greeter) every
couple of seconds, so it works however the screen was locked: hypridle after 5 minutes, a
keybind, or "Nexus, lock my computer". While locked it writes one short line to
$XDG_RUNTIME_DIR/nexus/lockinfo (readable by you only) that hyprlock shows under the clock:
how long you've been away, notifications that came in, the weather and what's next today.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from nexus.app.services import Services

# /proc/<pid>/comm holds at most 15 characters
LOCKERS = ("hyprlock", "swaylock", "gtklock", "kscreenlocker_greet"[:15])
# The NEXUS shell reports "idle" this long after the last input (ui/shell/shell.qml IdleMonitor).
IDLE_REPORT_DELAY = 180


def locker_running(proc: Path = Path("/proc")) -> bool:
    uid = os.getuid()
    if not proc.is_dir():  # macOS: no /proc, and no separate locker process to look for
        return False
    for d in proc.iterdir():
        if not d.name.isdigit():
            continue
        try:
            if d.stat().st_uid != uid:
                continue
            if (d / "comm").read_text().strip() in LOCKERS:
                return True
        except OSError:
            continue
    return False


def duration(seconds: float) -> str:
    m = int(seconds // 60)
    if m < 1:
        return "less than a minute"
    if m < 60:
        return f"{m} min"
    h, m = divmod(m, 60)
    return f"{h} h {m} min" if m else f"{h} h"


def line_path() -> Path:
    return Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "nexus" / "lockinfo"


def clear_line() -> None:
    try:
        line_path().unlink()
    except OSError:
        pass


@dataclass
class Away:
    since: float                          # when you actually left (before the idle lock)
    doing: str = ""                       # "Zen Browser: NEXUS-KDE on GitHub (25 min)"
    extras: list[str] = field(default_factory=list)  # weather, next event (fetched once)
    line_at: float = 0.0

    @classmethod
    async def begin(cls, s: "Services", activity: Any) -> "Away":
        now = time.time()
        since = now
        doing = ""
        if activity is not None:
            if activity.idle and activity.idle_since:  # locked by the idle timer: you left earlier
                since = min(now, activity.idle_since - IDLE_REPORT_DELAY)
            if activity.app:
                from nexus.companion.activity import clean_title

                title = clean_title(activity.app, activity.title)
                on_it = (min(now, since) - activity._seg_start) / 60
                doing = activity.app + (f": {title}" if title else "") + (f" ({int(on_it)} min)" if on_it >= 2 else "")
        if not doing and s.desktop is not None and s.desktop.available:
            try:
                win = await s.desktop.active_window()
                if win:
                    doing = f"{win.app_class}: {win.title[:80]}"
            except Exception:
                pass
        away = cls(since=since, doing=doing)
        away.extras = await _extras(s)
        return away

    async def write_line(self, s: "Services", listener: Any) -> None:
        parts = [f"Away {duration(time.time() - self.since)}"]
        mode = getattr(s, "extras", {}).get("away")
        if mode is not None and mode.on:  # Away mode: say so first, with the battery and the agents
            parts = [mode.lock_line(), parts[0]]
        if listener is not None:
            n = len(listener.since(time.time() - self.since))
            if n:
                parts.append(f"{n} notification{'s' if n != 1 else ''}")
        parts += self.extras
        path = line_path()
        try:
            path.parent.mkdir(mode=0o700, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write("  ·  ".join(parts) + "\n")
            tmp.replace(path)
        except OSError:
            pass
        self.line_at = time.time()


async def _extras(s: "Services") -> list[str]:
    """Weather and what's next today, fetched once per lock (only if set up)."""
    import asyncio

    from nexus.companion import briefing

    out: list[str] = []
    try:
        w, agenda = await asyncio.wait_for(asyncio.gather(briefing._weather(s), briefing._agenda(s)), 10)
    except Exception:
        return out
    if isinstance(w, dict):
        try:
            out.append(f"{w['now']['temperature']} {w['now']['summary']}")
        except (KeyError, TypeError):
            pass
    if isinstance(agenda, list) and agenda and agenda[0] != "nothing":
        out.append(f"Next: {agenda[0][:40]}")
    return out
