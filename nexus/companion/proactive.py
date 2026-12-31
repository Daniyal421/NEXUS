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
from nexus.companion import briefing, lockscreen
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
    "hot": "Your CPU is running hot, {temp} degrees. Maybe close something heavy.",
    "memory": "Memory's almost full, {percent}% used. {top} is using the most.",
    "hot_gpu": "Your GPU is running hot, {temp} degrees.",
    "vram": "GPU memory is nearly full, {percent}% used. {top} is using the most.",
    "reminder": "Reminder: {text}",
    "calendar": "{title} starts in {minutes} minutes.",
    "message": "{who}",  # e.g. "New messages: 2 on Discord from Sam, Aisha."
    "welcome": "Welcome back.",
    "unlocked": "Welcome back. You were away {away_for}.",
    "break": "You've been at it for {hours} without a break. Maybe stretch for a minute?",
    "late": "It's {time}. Just saying.",
    "job": "{what}",
    "briefing": "Morning.",
    "hello": "Hey, I'm up.",
    "small_talk": "",
}
URGENT = {"battery_critical", "reminder", "calendar", "job"}
BUDGET_FREE = {"unlocked"}  # asked for every time: not counted against max_per_hour
# Exact wording matters more than personality here (and they're time-critical).
VERBATIM = {"battery_critical", "reminder", "calendar", "job", "message"}
PURPOSE = {
    "battery": "Warn that the battery is low and suggest plugging in.",
    "disk": "Say the drive is nearly full and offer to find what's taking the space.",
    "hot": "Say the CPU has been running very hot for a while and suggest closing heavy apps or checking the vents.",
    "hot_gpu": "Say the graphics card has been very hot for a while and suggest closing a game or heavy app, or checking the vents.",
    "vram": "Say the graphics card's memory is nearly full, name the app using the most (if given), and say voice and replies may slow down until it's closed.",
    "memory": "Say the computer's memory (RAM) is almost full, name the app using the most, and offer to help close something.",
    "break": "Gently suggest a short break (stretch, water, look away from the screen).",
    "late": "Gently point out how late it is and suggest wrapping up for the night, without nagging.",
    "briefing": "Give a quick briefing for the start of their day: weather in one sentence, then what's on today (calendar, reminders, mail, missed notifications), a low battery if listed, and a one-line pick-up-where-you-left-off from what they worked on yesterday or interrupted tasks. Skip empty or 'not set up' sections, except: if weather isn't set up, ask which city they're in.",
    "hello": "They just logged in. Say hi, then in one or two sentences: the time, the weather in a few words, and only what matters from the facts (open todos, timers, today's calendar or reminders, a low battery, missed notifications). Skip empty or 'not set up' sections. Keep it short.",
    "welcome": "They just came back to the computer. Welcome them back; mention what they missed only if there is something.",
    "unlocked": "They just unlocked the computer. Welcome them back and say how long they were away (away_for). Then what they missed while away, only if there is something (notifications_while_away: who and which app; reminders or calendar items that came up). Then remind them what they were doing before they left (before_you_left) so they can pick it up. Skip empty sections. Say only what the facts say: no guessing why something happened or what a notification means. Two to four short sentences.",
    "small_talk": "Make one casual, friendly remark or offer about the given angle (what they're doing, the music, the weather or the time of day), using only the facts given. Trust part_of_day for how early or late it is. Don't assume food, drinks, feelings or how long they've worked. If nothing good, output SKIP.",
}


async def now_playing() -> str:
    """"Artist - Title" of whatever is playing (MPRIS via playerctl), or ""."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "playerctl", "metadata", "--format", "{{status}}|{{artist}}|{{title}}",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), 3)
    except (OSError, TimeoutError):
        return ""
    status, _, rest = out.decode(errors="replace").strip().partition("|")
    artist, _, title = rest.partition("|")
    if status != "Playing" or not title:
        return ""
    return f"{artist} - {title}" if artist else title


def too_similar(text: str, recent: list[str], threshold: float = 0.6) -> bool:
    """True if `text` mostly repeats one of `recent` (word-level), so small talk doesn't loop."""
    from difflib import SequenceMatcher

    words = re.findall(r"\w+", text.casefold())
    return any(SequenceMatcher(None, words, re.findall(r"\w+", r.casefold())).ratio() >= threshold for r in recent)


def in_hours(now: datetime, window: str) -> bool:
    """`window` like "10:00-23:00" or "09:00-02:00" (wraps midnight). Malformed → always allowed."""
    try:
        a, b = (datetime.strptime(x.strip(), "%H:%M").time() for x in window.split("-", 1))
    except ValueError:
        return True
    t = now.time()
    return a <= t < b if a <= b else (t >= a or t < b)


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



def quiet_app(win, apps: list[str]) -> bool:
    """The focused window belongs to one of the apps NEXUS shouldn't interrupt (class or title match)."""
    text = f"{win.app_class or ''} {win.title or ''}".casefold()
    return any(a and re.search(rf"(?<![a-z0-9]){re.escape(a)}(?![a-z0-9])", text) for a in (x.casefold().strip() for x in apps))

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
        self._recent_alerts: dict[str, float] = {}
        self._hot_streak = 0
        self._unlocked_at = 0.0
        self._away = None  # lockscreen.Away while the screen is locked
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
        if self.cfg.welcome_after_unlock_minutes:
            self._tasks.append(asyncio.create_task(self._lock_loop()))
        if self.cfg.morning_briefing or self.cfg.login_hello:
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
        if not urgent and kind not in BUDGET_FREE:
            hour_ago = time.time() - 3600
            if sum(1 for t in self._spoken if t > hour_ago) >= self.cfg.max_per_hour:
                return "hourly budget used"
            if self.s.desktop and self.s.desktop.available and (self.cfg.skip_when_fullscreen or self.cfg.quiet_in_apps):
                try:
                    win = await asyncio.wait_for(self.s.desktop.active_window(), 1.0)
                    if win and self.cfg.skip_when_fullscreen and win.fullscreen:
                        return "fullscreen"
                    if win and quiet_app(win, self.cfg.quiet_in_apps):
                        return f"you're in {win.app_class or win.title}, which is on the quiet list"
                except Exception:
                    pass
        return None

    async def why_quiet(self) -> str:
        """For "why are you so quiet?": what's holding NEXUS back right now."""
        why = await self._blocked("small_talk", False)
        hour_ago = time.time() - 3600
        used = sum(1 for t in self._spoken if t > hour_ago)
        budget = f"{used} of {self.cfg.max_per_hour} unprompted remarks used this hour"
        return f"Holding back: {why}. ({budget})" if why else f"Nothing is holding me back right now ({budget})."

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
        from nexus.companion.naming import brand

        system = brand(persona.split("A feel for the tone")[0] + "\n" + PHRASE_PROMPT.format(limit=limit),
                       self.s.config.general.assistant_name)
        user = f"What happened ({kind}): {situation}\nFacts: {json.dumps(facts, default=str, ensure_ascii=False)}"
        try:
            out = await asyncio.wait_for(collect(models.provider.stream_chat(
                models.active, [ChatMessage("system", system), ChatMessage("user", user)],
                options=models.options(max_output_tokens=140 if long else 60,
                                       temperature=0.9 if kind == "small_talk" else 0.6),
            )), timeout=12)
            text = re.sub(r"\s+", " ", out.text).strip().strip('"')
        except Exception as exc:
            log.debug("Proactive phrasing fell back to the template: %s", exc)
            return fallback
        if not text or text.upper().startswith("SKIP"):
            return fallback
        from nexus.core.orchestrator import _clean

        text = _clean(text)[:600]
        if kind == "small_talk" and too_similar(text, getattr(self, "_recent_small_talk", [])):
            log.info("Proactive small talk dropped: too close to something said recently")
            return ""
        return text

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
        # Gathering + phrasing a briefing takes longer than the event bus lets a handler run
        # (10 s, then it's cancelled), so it runs as its own task.
        task = asyncio.create_task(self._greet_return(float(e.payload.get("away_seconds", 0))))
        self._tasks = [t for t in self._tasks if not t.done()] + [task]

    async def _greet_return(self, away: float) -> None:
        try:
            await self._greet_return_inner(away)
        except Exception:
            log.exception("Welcome back / briefing failed")

    async def _greet_return_inner(self, away: float) -> None:
        if self.cfg.welcome_after_unlock_minutes and (lockscreen.locker_running() or time.time() - self._unlocked_at < 180):
            return  # coming back through the lock screen: the unlock greeting covers it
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
        if self.activity and self.activity.idle:
            return
        if self.cfg.morning_briefing and briefing.part_of_day() == "morning":
            if await self._briefing():
                return
        if self.cfg.login_hello:
            await self._hello()

    async def _hello(self) -> bool:
        """A short hello the first time NEXUS starts each day (i.e. at login), outside the morning briefing."""
        if self._state.get("briefed") == datetime.now().strftime("%Y-%m-%d") or not self._once_per_day("hello"):
            return False
        facts = await briefing.gather(self.s, listener=self.listener, activity=self.activity)
        timers = self.s.extras.get("timers")
        if timers is not None:
            try:
                running = [t.describe() for t in timers.list()]
                if running:
                    facts["timers_running"] = running
            except Exception:
                pass
        facts.pop("yesterday", None)
        return await self.say("hello", facts, long=True) is not None

    # ── lock screen ──────────────────────────────────────────────────────
    async def _lock_loop(self) -> None:
        """Watches for the lock screen (however it was started). While locked, keeps the line
        under its clock current; on unlock, says how long you were away, what you missed and
        what you were doing before."""
        while True:
            try:
                await asyncio.sleep(2)
                locked = lockscreen.locker_running()
                if locked and self._away is None:
                    self._away = await lockscreen.Away.begin(self.s, self.activity)
                    await self._away.write_line(self.s, self.listener)
                elif locked and self._away is not None:
                    if time.time() - self._away.line_at >= 30:
                        await self._away.write_line(self.s, self.listener)
                elif not locked and self._away is not None:
                    away, self._away = self._away, None
                    lockscreen.clear_line()
                    self._unlocked_at = time.time()
                    task = asyncio.create_task(self._greet_unlock(away))
                    self._tasks = [t for t in self._tasks if not t.done()] + [task]
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Lock screen watch failed")
                await asyncio.sleep(10)

    async def _greet_unlock(self, away: "lockscreen.Away") -> None:
        try:
            seconds = time.time() - away.since
            if seconds < self.cfg.welcome_after_unlock_minutes * 60:
                return
            await asyncio.sleep(1.5)  # let the desktop come back first
            facts = await briefing.gather(self.s, listener=self.listener, kind="welcome", away_seconds=seconds)
            facts["away_for"] = lockscreen.duration(seconds)
            if away.doing:
                facts["before_you_left"] = away.doing
            await self.say("unlocked", facts, long=True)
        except Exception:
            log.exception("Unlock greeting failed")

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
            if tick % 2 == 0:
                try:
                    await self._check_health()
                except Exception:
                    log.exception("Health check failed")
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

    def _once_per(self, key: str, seconds: float) -> bool:
        now = time.time()
        if now - self._recent_alerts.get(key, 0.0) < seconds:
            return False
        self._recent_alerts[key] = now
        return True

    async def _check_health(self) -> None:
        """CPU temperature and memory pressure; each warns at most every 2 h."""
        temp = cpu_temperature()
        self._hot_streak = self._hot_streak + 1 if temp is not None and temp >= self.cfg.hot_cpu_celsius else 0
        if self._hot_streak >= 2 and self._once_per("hot", 7200):  # hot for two checks in a row (~4 min)
            await self.say("hot", {"temp": round(temp or 0)})
            return
        mem = memory_pressure()
        if mem and mem[0] >= self.cfg.memory_warn_percent and self._once_per("memory", 7200):
            await self.say("memory", {"percent": mem[0], "top": mem[1]})
            return
        gpu = await gpu_status()
        if gpu is None:
            return
        self._gpu_hot_streak = getattr(self, "_gpu_hot_streak", 0) + 1 if gpu["temp"] >= self.cfg.hot_gpu_celsius else 0
        if self._gpu_hot_streak >= 2 and self._once_per("hot_gpu", 7200):
            await self.say("hot_gpu", {"temp": gpu["temp"]})
            return
        self._vram_streak = getattr(self, "_vram_streak", 0) + 1 if gpu["percent"] >= self.cfg.vram_warn_percent else 0
        if self._vram_streak >= 2 and self._once_per("vram", 7200):
            await self.say("vram", {"percent": gpu["percent"], "top": gpu["top"] or "something",
                                    "top_mb": gpu["top_mb"]})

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
        gap = max(5, self.cfg.small_talk_gap_minutes)
        if not in_hours(datetime.now(), self.cfg.small_talk_hours) or time.time() - self._last_any < gap * 60:
            return
        if random.random() > 1 / max(4, gap / 2):  # once eligible, usually within about half the gap
            return
        facts = await self._small_talk_facts(a)
        if not facts:
            return
        said = await self.say("small_talk", facts)
        if said is not None:
            self._bump_today("small_talk")
            self._recent_small_talk = ([said] + self._recent_small_talk)[:4]

    async def _small_talk_facts(self, a) -> dict[str, Any] | None:
        """Pick one thing to talk about, so the remarks don't all sound the same."""
        from nexus.companion.activity import clean_title

        now = datetime.now()
        h = now.hour
        part = ("past midnight" if h < 5 else "early morning" if h < 9 else "morning" if h < 12
                else "afternoon" if h < 17 else "evening" if h < 21 else "late evening")
        base: dict[str, Any] = {"time": now.strftime("%H:%M"), "part_of_day": part}
        title = clean_title(a.app, a.title)
        angles: dict[str, dict[str, Any]] = {"the time of day": {"current_app": a.app}}
        if title:
            angles["what they're doing"] = {"current_app": a.app, "window": title}
        song = await now_playing()
        if song:
            angles["the music"] = {"now_playing": song}
        place = self.s.config.companion.location
        if place:
            try:
                from nexus.companion import weather

                w = await weather.forecast(place, self.s.config.companion.temperature_unit)
                angles["the weather"] = {
                    "weather_now": w["now"]["summary"], "temperature": w["now"]["temperature"],
                    "feels_like": w["now"]["feels_like"], "rain_chance_today": w["today"]["rain_chance"],
                    "tomorrow": f"{w['tomorrow']['summary']}, {w['tomorrow']['low']} to {w['tomorrow']['high']}"}
            except Exception:
                pass
        angle = random.choice(list(angles))
        recent = getattr(self, "_recent_small_talk", None)
        if recent is None:
            recent = self._recent_small_talk = []
        extra = {"already_said_recently (say something different, new opening)": recent} if recent else {}
        return {**base, "angle": angle, **angles[angle], **extra}


def cpu_temperature() -> float | None:
    """The CPU package temperature in °C (k10temp Tctl / coretemp), or None."""
    for hw in sorted(Path("/sys/class/hwmon").glob("hwmon*")):
        try:
            name = (hw / "name").read_text().strip()
        except OSError:
            continue
        if name in ("k10temp", "coretemp", "zenpower"):
            try:
                return int((hw / "temp1_input").read_text()) / 1000
            except (OSError, ValueError):
                return None
    return None


_NEXUS_GPU = re.compile(r"whisper|ollama|llama-server|swaync|Xwayland|Hyprland|quickshell", re.I)


def _nvidia_awake() -> bool:
    """False when the NVIDIA GPU is powered down (asking it would wake it and cost battery)."""
    found = False
    for dev in Path("/sys/bus/pci/devices").glob("*"):
        try:
            if (dev / "vendor").read_text().strip() != "0x10de" or not (dev / "class").read_text().startswith("0x03"):
                continue
            found = True
            if (dev / "power/runtime_status").read_text().strip() != "suspended":
                return True
        except OSError:
            continue
    return False  # no NVIDIA GPU, or it's asleep


async def gpu_status() -> dict[str, Any] | None:
    """NVIDIA GPU temperature and memory, plus the biggest non-NEXUS user of its memory."""
    if not shutil.which("nvidia-smi") or not _nvidia_awake():
        return None

    async def smi(*args: str) -> str:
        proc = await asyncio.create_subprocess_exec("nvidia-smi", *args, "--format=csv,noheader,nounits",
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), 5)
        return out.decode(errors="replace").strip()

    try:
        temp, used, total, util = [x.strip() for x in (await smi("--query-gpu=temperature.gpu,memory.used,memory.total,utilization.gpu")).splitlines()[0].split(",")]
        apps = await smi("--query-compute-apps=pid,process_name,used_memory")
    except (OSError, TimeoutError, ValueError, IndexError):
        return None
    top, top_mb = "", 0
    for line in apps.splitlines():
        parts = [x.strip() for x in line.split(",")]
        if len(parts) == 3 and parts[2].isdigit() and not _NEXUS_GPU.search(parts[1]) and int(parts[2]) > top_mb:
            top, top_mb = Path(parts[1]).name, int(parts[2])
    try:
        used_i, total_i = int(float(used)), int(float(total))
        return {"temp": round(float(temp)), "used_mb": used_i, "total_mb": total_i, "percent": round(used_i / total_i * 100),
                "load": int(float(util)), "top": top, "top_mb": top_mb}
    except (ValueError, ZeroDivisionError):
        return None


def memory_pressure() -> tuple[int, str] | None:
    """(percent of RAM in use, name of the process using the most), or None."""
    try:
        info = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines() if ":" in line)
        total = int(info["MemTotal"].split()[0])
        avail = int(info["MemAvailable"].split()[0])
    except (OSError, KeyError, ValueError):
        return None
    percent = round((1 - avail / total) * 100)
    if percent < 85:  # only walk /proc when it matters
        return percent, ""
    top, top_rss = "something", 0
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            status = (proc / "status").read_text()
        except OSError:
            continue
        rss = name = None
        for line in status.splitlines():
            if line.startswith("Name:"):
                name = line.split(None, 1)[1] if len(line.split()) > 1 else None
            elif line.startswith("VmRSS:"):
                rss = int(line.split()[1])
        if rss and rss > top_rss and name:
            top, top_rss = name, rss
    return percent, top
