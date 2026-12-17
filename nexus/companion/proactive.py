"""NEXUS speaking up on its own.

Sources of things worth saying:
  urgent   battery critical, reminders, a calendar event in 10 min, a watched job finishing
  useful   battery low, disk nearly full, who messaged you, welcome back + what you missed,
           the morning briefing
  social   a break after a long stretch, a late-night nudge, the odd remark about what
           you're doing (a few a day at most)

Every line goes through one gate (``say``): off / muted / quiet hours / fullscreen /
hourly budget / NEXUS busy. Urgent lines skip the budget and the fullscreen check but
still respect mute. After speaking, the voice engine opens the follow-up window so
the user can just answer.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import shutil
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from nexus.ai.provider import ChatMessage, collect
from nexus.companion import briefing
from nexus.companion import calendar as cal
from nexus.core.events import Event
from nexus.notifications.manager import in_quiet_hours

if TYPE_CHECKING:
    from nexus.app.services import Services
    from nexus.companion.activity import ActivityTracker
    from nexus.companion.listener import NotificationListener
    from nexus.core.orchestrator import Orchestrator

log = logging.getLogger("nexus.proactive")

PHRASE_PROMPT = """You are NEXUS, the user's voice assistant, speaking up on your own (they didn't ask).
Say it the way a relaxed, plain-spoken friend would, in character: {limit}.
Use only the facts given; never invent anything (no plans, debts, dates or details that aren't in the facts).
You live in the computer: never offer anything physical (coffee, snacks, bringing things).
Plain words: no metaphors, no jokes about being a machine. No greeting unless it's a welcome or a briefing.
No emoji, no lists, no markdown. Output only what you'd say."""

TEMPLATES = {
    "battery": "Heads up, battery's at {percent}%.",
    "battery_critical": "Battery's at {percent}%, plug in now or it'll die.",
    "disk": "Your {mount} drive is {percent}% full, might be worth a clear-out.",
    "reminder": "Reminder: {text}",
    "calendar": "{title} starts in {minutes} minutes.",
    "message": "{who}",  # e.g. "New messages: 2 on Discord from Sam, Aisha."
    "welcome": "Welcome back.",
    "break": "You've been at it for {hours} without a break. Maybe stretch for a minute?",
    "late": "It's {time}. Just saying.",
    "job": "{what}",
    "briefing": "Morning.",
    "small_talk": "",
}
URGENT = {"battery_critical", "reminder", "calendar", "job"}
# Exact wording matters more than personality here (and they're time-critical).
VERBATIM = {"battery_critical", "reminder", "calendar", "job", "message"}
PURPOSE = {
    "battery": "Warn that the battery is low and suggest plugging in.",
    "disk": "Say the drive is nearly full and offer to find what's taking the space.",
    "break": "Gently suggest a short break (stretch, water, look away from the screen).",
    "late": "Gently point out how late it is and suggest wrapping up for the night, without nagging.",
    "briefing": "Give a quick briefing for the start of their day. Skip empty or 'not set up' sections, except: if weather isn't set up, ask which city they're in.",
    "welcome": "They just came back to the computer. Welcome them back; mention what they missed only if there is something.",
    "small_talk": "Make one casual, genuinely useful or friendly remark or offer about what they're doing. If nothing good, output SKIP.",
}


def is_late(now: datetime, after: str) -> bool:
    """Between `after` (e.g. "01:30" or "23:45") and 05:00."""
    from datetime import time as dtime

    start = datetime.strptime(after, "%H:%M").time()
    t = now.time()
    if start < dtime(5, 0):
        return start <= t < dtime(5, 0)
    return t >= start or t < dtime(5, 0)


def battery() -> tuple[int, str] | None:
    for bat in sorted(Path("/sys/class/power_supply").glob("BAT*")):
        try:
            return int((bat / "capacity").read_text().strip()), (bat / "status").read_text().strip()
        except (OSError, ValueError):
            continue
    return None


class Proactive:
    def __init__(self, services: "Services", orchestrator: "Orchestrator", *,
                 listener: "NotificationListener | None" = None, activity: "ActivityTracker | None" = None) -> None:
        self.s = services
        self.orch = orchestrator
        self.listener = listener
        self.activity = activity
        self._spoken: deque[float] = deque(maxlen=50)  # times of non-urgent lines
        self._last_any = 0.0
        self._last_kind: dict[str, float] = defaultdict(float)
        self._battery_warned: set[int] = set()
        self._break_nudged_for = 0.0
        self._calendar_done: set[str] = set()
        self._msg_buffer: list[dict] = []
        self._msg_flush: asyncio.Task | None = None
        self._tasks: list[asyncio.Task] = []
        self._lock = asyncio.Lock()
        self._state_file = services.config.paths.state_dir / "proactive.json"
        self._state = self._load_state()
        self.quiet_until = 0.0

    @property
    def cfg(self):
        return self.s.config.proactive

    # ── persistence of "once a day" things ──────────────────────────────
    def _load_state(self) -> dict[str, Any]:
        try:
            return json.loads(self._state_file.read_text())
        except (OSError, ValueError):
            return {}

    def _save_state(self) -> None:
        try:
            self._state_file.parent.mkdir(parents=True, exist_ok=True)
            self._state_file.write_text(json.dumps(self._state))
        except OSError:
            pass

    def _once_per_day(self, key: str, day: str | None = None) -> bool:
        """True the first time it's asked for `key` on this (logical) day."""
        day = day or datetime.now().strftime("%Y-%m-%d")
        if self._state.get(key) == day:
            return False
        self._state[key] = day
        self._save_state()
        return True

    def _count_today(self, key: str) -> int:
        day = datetime.now().strftime("%Y-%m-%d")
        entry = self._state.get(key, {})
        return entry.get(day, 0) if isinstance(entry, dict) else 0

    def _bump_today(self, key: str) -> None:
        day = datetime.now().strftime("%Y-%m-%d")
        self._state[key] = {day: self._count_today(key) + 1}
        self._save_state()

    # ── lifecycle ────────────────────────────────────────────────────────
    async def start(self) -> None:
        if not self.cfg.enabled:
            return
        bus = self.s.bus
        bus.subscribe("notification.shown", self._on_notification_shown)
        bus.subscribe("desktop.notification", self._on_desktop_notification)
        bus.subscribe("user.active", self._on_user_active)
        self._tasks.append(asyncio.create_task(self._loop()))
        if self.cfg.morning_briefing:
            self._tasks.append(asyncio.create_task(self._startup_briefing()))
        log.info("Proactive engine on")

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()

    # ── the gate ─────────────────────────────────────────────────────────
    async def _blocked(self, kind: str, urgent: bool) -> str | None:
        n = self.s.config.notifications
        if not self.cfg.enabled:
            return "off"
        if n.muted:
            return "muted"
        if time.time() < self.quiet_until and not urgent:
            return "asked to be quiet"
        if not urgent and in_quiet_hours(n.quiet_hours_start, n.quiet_hours_end):
            return "quiet hours"
        if not urgent:
            hour_ago = time.time() - 3600
            if sum(1 for t in self._spoken if t > hour_ago) >= self.cfg.max_per_hour:
                return "hourly budget used"
            if self.cfg.skip_when_fullscreen and self.s.hyprland and self.s.hyprland.available:
                try:
                    win = await asyncio.wait_for(self.s.hyprland.active_window(), 1.0)
                    if win and win.fullscreen:
                        return "fullscreen"
                except Exception:
                    pass
        return None

    async def _wait_until_free(self, limit: float) -> bool:
        """Don't talk over a request in progress or while the user is speaking."""
        deadline = time.monotonic() + limit
        voice = self.s.extras.get("voice")
        while time.monotonic() < deadline:
            busy = self.orch.busy or (voice is not None and getattr(voice, "mode", "sleep") in ("listen",) )
            busy = busy or (voice is not None and getattr(voice.player, "playing", False))
            if not busy:
                return True
            await asyncio.sleep(1.0)
        return False

    async def say(self, kind: str, facts: dict[str, Any], *, urgent: bool | None = None, long: bool = False) -> str | None:
        """Speak up. Returns what was said, or None if the gate held it back."""
        urgent = kind in URGENT if urgent is None else urgent
        async with self._lock:
            why = await self._blocked(kind, urgent)
            if why:
                log.info("Proactive %s held back: %s", kind, why)
                return None
            if not await self._wait_until_free(90 if urgent else 30):
                log.info("Proactive %s dropped: busy", kind)
                return None
            text = await self._phrase(kind, facts, long=long)
            if not text:
                return None
            if not urgent:
                self._spoken.append(time.time())
            self._last_any = time.time()
            self._last_kind[kind] = time.time()
            try:
                conv = self.orch.conversation
                await self.s.store.call(self.s.store.add_message, conv.conversation_id, "assistant", text)
            except Exception:
                pass
            await self.s.bus.publish(Event("assistant.proactive", {"text": text, "kind": kind, "urgent": urgent,
                                                                   "speak": self.cfg.speak}, source="proactive"))
            log.info("Proactive %s: %s", kind, text)
            return text

    async def _phrase(self, kind: str, facts: dict[str, Any], *, long: bool) -> str:
        template = TEMPLATES.get(kind, "")
        fallback = ""
        try:
            fallback = template.format(**facts) if template else ""
        except (KeyError, IndexError, ValueError):
            fallback = template.split("{")[0].strip()
        models = self.s.models
        if kind in VERBATIM or not (self.cfg.phrase_with_model and models):
            return fallback
        from nexus.ai.prompts import PERSONALITIES

        persona = PERSONALITIES.get(self.s.config.general.personality, PERSONALITIES["default"])
        limit = ("two to four short spoken sentences, the most useful things first" if long
                 else "one short sentence, at most 20 words")
        situation = PURPOSE.get(kind, "")
        system = persona.split("A feel for the tone")[0] + "\n" + PHRASE_PROMPT.format(limit=limit)
        user = f"What happened ({kind}): {situation}\nFacts: {json.dumps(facts, default=str, ensure_ascii=False)}"
        try:
            out = await asyncio.wait_for(collect(models.provider.stream_chat(
                models.active, [ChatMessage("system", system), ChatMessage("user", user)],
                options=models.options(max_output_tokens=140 if long else 60, temperature=0.6),
            )), timeout=12)
            text = re.sub(r"\s+", " ", out.text).strip().strip('"')
        except Exception as exc:
            log.debug("Proactive phrasing fell back to the template: %s", exc)
            return fallback
        if not text or text.upper().startswith("SKIP"):
            return fallback
        from nexus.core.orchestrator import _clean

        return _clean(text)[:600]

    # ── event-driven sources ─────────────────────────────────────────────
    async def _on_notification_shown(self, e: Event) -> None:
        p = e.payload
        if not self.cfg.reminders or p.get("source") != "automation":
            return
        title = str(p.get("title", ""))
        if title.startswith("Reminder"):
            await self.say("reminder", {"text": str(p.get("body", ""))[:200]})

    def _is_message_app(self, app: str) -> bool:
        a = app.casefold()
        return any(m in a for m in self.cfg.message_apps)

    async def _on_desktop_notification(self, e: Event) -> None:
        p = e.payload
        app = str(p.get("app", ""))
        if not (self.cfg.announce_messages and self._is_message_app(app)):
            return
        if self.activity and app.casefold() in (self.activity.app or "").casefold():
            return  # they're looking at it
        self._msg_buffer.append(p)
        if self._msg_flush is None or self._msg_flush.done():
            self._msg_flush = asyncio.create_task(self._flush_messages())

    async def _flush_messages(self) -> None:
        await asyncio.sleep(8)  # gather a burst into one line
        batch, self._msg_buffer = self._msg_buffer, []
        if not batch or time.time() - self._last_kind["message"] < 90:
            return
        by_app: dict[str, list[dict]] = defaultdict(list)
        for m in batch:
            by_app[m["app"]].append(m)
        parts = []
        for app, ms in by_app.items():
            senders = sorted({m["title"] for m in ms if m.get("title")})[:3]
            entry = {"app": app, "count": len(ms), "from": senders}
            if self.cfg.announce_message_text:
                entry["text"] = [m["body"][:140] for m in ms[:2]]
            parts.append(entry)
        who = "; ".join(f"{len(by_app[e['app']])} on {e['app']}" + (f" from {', '.join(e['from'])}" if e["from"] else "") for e in parts)
        await self.say("message", {"who": f"New message{'s' if len(batch) > 1 else ''}: {who}.", "messages": parts})

    async def _on_user_active(self, e: Event) -> None:
        away = float(e.payload.get("away_seconds", 0))
        if self.cfg.morning_briefing and briefing.part_of_day() == "morning" and away >= 1800:
            if await self._briefing():
                return
        mins = self.cfg.welcome_back_minutes
        if mins and away >= mins * 60:
            facts = await briefing.gather(self.s, listener=self.listener, kind="welcome", away_seconds=away)
            facts["away_for"] = f"{int(away // 3600)} h {int(away % 3600 // 60)} min" if away >= 3600 else f"{int(away // 60)} min"
            await self.say("welcome", facts, long="notifications_while_away" in facts)

    async def _briefing(self) -> bool:
        if not self._once_per_day("briefed"):
            return False
        facts = await briefing.gather(self.s, listener=self.listener, activity=self.activity)
        return await self.say("briefing", facts, long=True) is not None

    async def _startup_briefing(self) -> None:
        await asyncio.sleep(25)  # let the model warm up and the user settle
        if briefing.part_of_day() == "morning" and not (self.activity and self.activity.idle):
            await self._briefing()

    # ── periodic sources ─────────────────────────────────────────────────
    async def _loop(self) -> None:
        tick = 0
        while True:
            await asyncio.sleep(60)
            tick += 1
            if self.activity:
                try:
                    await self.activity.tick()
                except Exception:
                    log.exception("Activity tick failed")
            for check in (self._check_battery, self._check_calendar, self._check_break, self._check_late, self._check_small_talk):
                try:
                    await check()
                except Exception:
                    log.exception("Proactive check %s failed", check.__name__)
            if tick % 30 == 1:
                try:
                    await self._check_disk()
                except Exception:
                    log.exception("Disk check failed")

    async def _check_battery(self) -> None:
        b = battery()
        if not b:
            return
        percent, status = b
        if status in ("Charging", "Full", "Not charging"):
            self._battery_warned.clear()
            return
        for level in sorted(self.cfg.battery_warn_percent):
            if percent <= level and level not in self._battery_warned:
                self._battery_warned |= {lv for lv in self.cfg.battery_warn_percent if lv >= level}
                await self.say("battery_critical" if level <= 5 else "battery", {"percent": percent})
                return

    async def _check_disk(self) -> None:
        for mount in ("/", str(Path.home())):
            try:
                u = shutil.disk_usage(mount)
            except OSError:
                continue
            percent = round(u.used / u.total * 100)
            if percent >= self.cfg.disk_warn_percent and self._once_per_day(f"disk:{mount}"):
                await self.say("disk", {"mount": "home" if mount != "/" else "system", "percent": percent,
                                        "free_gb": round(u.free / 1e9)})
                return

    async def _check_calendar(self) -> None:
        if not cal.configured(self.s.config.companion):
            return
        now = datetime.now().astimezone()
        for ev in await cal.events(self.s.config.companion, now, now + timedelta(minutes=12)):
            if ev["all_day"]:
                continue
            key = f"{ev['title']}@{ev['start'].isoformat()}"
            minutes = round((ev["start"] - now).total_seconds() / 60)
            if key not in self._calendar_done and 0 <= minutes <= 11:
                self._calendar_done.add(key)
                await self.say("calendar", {"title": ev["title"], "minutes": max(1, minutes), "location": ev["location"]})

    async def _check_break(self) -> None:
        a = self.activity
        limit = self.cfg.break_after_minutes
        if not (limit and a and a.idle_known) or a.idle:
            return
        stretch = a.stretch_minutes()
        if stretch >= limit and self._break_nudged_for != a.active_since:
            self._break_nudged_for = a.active_since
            h, m = divmod(int(stretch), 60)
            await self.say("break", {"hours": f"{h} hours" + (f" {m} minutes" if m >= 10 else ""), "app": a.app})

    async def _check_late(self) -> None:
        at = self.cfg.late_night_after
        if not at or (self.activity and self.activity.idle):
            return
        now = datetime.now()
        if not is_late(now, at):
            return
        night = (now - timedelta(hours=6)).strftime("%Y-%m-%d")  # 01:30 belongs to the previous evening
        if self._once_per_day("late_night", night):
            await self.say("late", {"time": now.strftime("%H:%M"), "app": self.activity.app if self.activity else ""})

    async def _check_small_talk(self) -> None:
        per_day = self.cfg.small_talk_per_day
        a = self.activity
        if not per_day or not a or a.idle or not a.app or self._count_today("small_talk") >= per_day:
            return
        if not 10 <= datetime.now().hour < 23 or time.time() - self._last_any < 45 * 60:
            return
        if random.random() > 1 / 40:  # roughly once in 40 idle-ish minutes when eligible
            return
        from nexus.companion.activity import clean_title

        title = clean_title(a.app, a.title)
        if not title:
            return
        facts = {"current_app": a.app, "window": title, "minutes_without_break": round(a.stretch_minutes())}
        if await self.say("small_talk", facts) is not None:
            self._bump_today("small_talk")
