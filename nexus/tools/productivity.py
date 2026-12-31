"""Timers, focus sessions, a to-do list, a calculator, unit conversion, the microphone
and the cloud voice's credits."""
from __future__ import annotations

import asyncio
import re
import shutil
import time
from datetime import datetime
from typing import Literal

from pydantic import Field

from nexus.companion import calc
from nexus.companion.timers import TodoList, fmt_duration
from nexus.security.policy import RiskLevel
from nexus.tools.base import Tool, ToolArgs, ToolResult

_DUR = re.compile(r"(\d+(?:\.\d+)?)\s*(h|hr|hrs|hours?|m|min|mins|minutes?|s|sec|secs|seconds?)\b", re.I)


def parse_duration(text: str) -> float | None:
    """'1h 30m', '90 seconds', '2 min 5 s', '1:30' (m:s), '0:25:00' → seconds."""
    t = text.strip().lower()
    if re.fullmatch(r"\d+(?::\d{1,2}){1,2}", t):
        parts = [int(p) for p in t.split(":")]
        return float(parts[0] * 60 + parts[1]) if len(parts) == 2 else float(parts[0] * 3600 + parts[1] * 60 + parts[2])
    total, found = 0.0, False
    for num, unit in _DUR.findall(t):
        found = True
        total += float(num) * (3600 if unit.startswith("h") else 60 if unit.startswith("m") else 1)
    if not found and re.fullmatch(r"\d+(?:\.\d+)?", t):
        return float(t) * 60  # a bare number means minutes
    return total if found else None


def _timers(s):
    return s.extras.get("timers")


class SetTimer(Tool):
    name = "set_timer"
    description = ("Start a countdown timer that rings (spoken + notification) when it's done, to the second: "
                   "'timer for 10 minutes', 'tea timer 3 min', '90 second timer'. duration like '10 min', '1h 30m', '90 s'. "
                   "For a time of day or days ahead use set_reminder instead.")
    category = "productivity"
    risk = RiskLevel.REVERSIBLE

    class Args(ToolArgs):
        duration: str = Field(min_length=1, max_length=40, description="e.g. '10 min', '1h 30m', '90 s'")
        label: str = Field("", max_length=60, description="what it's for, e.g. 'tea', 'pasta'")

    def available(self, s):
        return (_timers(s) is not None, "timers not running")

    async def run(self, args, ctx):
        secs = parse_duration(args.duration)
        if not secs or secs < 1 or secs > 7 * 86400:
            return ToolResult.failure("duration must be between 1 second and 7 days, like '10 min' or '1h 30m'")
        t = await _timers(ctx.services).add(secs, args.label)
        ends = datetime.fromtimestamp(t.ends_at)
        return ToolResult.success(f"{(args.label + ' timer').strip().capitalize()} set for {fmt_duration(secs)} "
                                  f"(rings at {ends:%H:%M:%S})", {"id": t.id})


class ListTimers(Tool):
    name = "list_timers"
    description = "How long is left on the running timers and focus session ('how long left on my timer?')."
    category = "productivity"
    risk = RiskLevel.READ_ONLY

    def available(self, s):
        return (_timers(s) is not None, "timers not running")

    async def run(self, args, ctx):
        items = _timers(ctx.services).list()
        if not items:
            return ToolResult.success("No timers running")
        return ToolResult.success("; ".join(t.describe() for t in items))


class CancelTimer(Tool):
    name = "cancel_timer"
    description = "Stop a timer or the focus session: which = its label, its #number, 'focus' or 'all'."
    category = "productivity"
    risk = RiskLevel.REVERSIBLE

    class Args(ToolArgs):
        which: str = Field("all", max_length=60)

    def available(self, s):
        return (_timers(s) is not None, "timers not running")

    async def run(self, args, ctx):
        gone = await _timers(ctx.services).cancel(args.which)
        if not gone:
            return ToolResult.failure(f"no timer matching {args.which!r}")
        return ToolResult.success("Cancelled " + ", ".join(t.describe().split(":")[0] for t in gone))


class TimerControl(Tool):
    name = "timer_control"
    description = ("Pause or resume a timer or stopwatch (which = label, #number or 'all'), or snooze the timer that just "
                   "rang ('snooze', 'five more minutes'): it rings again after `minutes` (default 5).")
    category = "productivity"
    risk = RiskLevel.REVERSIBLE

    class Args(ToolArgs):
        action: Literal["pause", "resume", "snooze"]
        which: str = Field("all", max_length=60)
        minutes: float = Field(5, gt=0, le=240)

    def available(self, s):
        return (_timers(s) is not None, "timers not running")

    async def run(self, args, ctx):
        tm = _timers(ctx.services)
        if args.action == "snooze":
            t = await tm.snooze(args.minutes * 60)
            if t is None:
                return ToolResult.failure("no timer has just rung, so there's nothing to snooze")
            return ToolResult.success(f"Snoozed: it'll ring again in {fmt_duration(args.minutes * 60)}", {"id": t.id})
        done = await (tm.pause if args.action == "pause" else tm.resume)(args.which)
        if not done:
            return ToolResult.failure(f"no {'running' if args.action == 'pause' else 'paused'} timer matching {args.which!r}")
        return ToolResult.success(("Paused " if args.action == "pause" else "Resumed ") + "; ".join(t.describe() for t in done))


class Stopwatch(Tool):
    name = "stopwatch"
    description = ("A stopwatch that counts up: action 'start' (optional label), 'check' (how long so far), 'stop' "
                   "(says the final time and removes it). Pause/resume it with timer_control.")
    category = "productivity"
    risk = RiskLevel.REVERSIBLE

    class Args(ToolArgs):
        action: Literal["start", "check", "stop"] = "start"
        label: str = Field("", max_length=60)

    def available(self, s):
        return (_timers(s) is not None, "timers not running")

    async def run(self, args, ctx):
        tm = _timers(ctx.services)
        if args.action == "start":
            t = await tm.stopwatch(args.label)
            return ToolResult.success(f"Stopwatch #{t.id} started", {"id": t.id})
        watches = [t for t in tm.find(args.label or "all") if t.kind == "stopwatch"]
        if not watches:
            return ToolResult.failure("no stopwatch is running")
        if args.action == "check":
            return ToolResult.success("; ".join(t.describe() for t in watches))
        final = "; ".join(t.describe() for t in watches)
        for t in watches:
            await tm.cancel(t.id)
        return ToolResult.success(f"Stopped: {final}")


class FocusMode(Tool):
    name = "focus_mode"
    description = ("Start a single focus session for N minutes (for repeating work/break rounds use pomodoro): silences NEXUS's small talk, its notifications and "
                   "desktop notifications (Do Not Disturb), then says when it's over and turns everything back on. "
                   "action 'stop' ends it early.")
    category = "productivity"
    risk = RiskLevel.REVERSIBLE

    class Args(ToolArgs):
        action: Literal["start", "stop"] = "start"
        minutes: float = Field(25, ge=1, le=8 * 60)
        label: str = Field("", max_length=60)

    def available(self, s):
        return (_timers(s) is not None, "timers not running")

    async def run(self, args, ctx):
        timers = _timers(ctx.services)
        if args.action == "stop":
            gone = await timers.cancel("focus")
            return ToolResult.success("Focus session ended, notifications are back on" if gone else "No focus session running")
        t = await timers.start_focus(args.minutes, args.label)
        return ToolResult.success(f"Focus mode on for {fmt_duration(args.minutes * 60)} (until "
                                  f"{datetime.fromtimestamp(t.ends_at):%H:%M}). Notifications and small talk are off.")


class Pomodoro(Tool):
    name = "pomodoro"
    description = ("Pomodoro technique: rounds of focused work (Do Not Disturb on) with short breaks between them and a "
                   "long break every few rounds; NEXUS announces each change. action: start (work/short_break/"
                   "long_break minutes, rounds), skip (end the current work or break now), status, stop.")
    category = "productivity"
    risk = RiskLevel.REVERSIBLE
    keywords = ("pomodoro", "tomato")

    class Args(ToolArgs):
        action: Literal["start", "skip", "status", "stop"] = "start"
        work: float = Field(25, ge=1, le=180)
        short_break: float = Field(5, ge=1, le=60)
        long_break: float = Field(15, ge=1, le=120)
        rounds: int = Field(4, ge=1, le=12)

    def available(self, s):
        return (_timers(s) is not None, "timers not running")

    async def run(self, args, ctx):
        timers = _timers(ctx.services)
        if args.action == "stop":
            p = await timers.stop_pomodoro()
            if p is None:
                return ToolResult.success("No pomodoro running")
            return ToolResult.success(f"Pomodoro stopped after {fmt_duration(p.get('focused', 0.0))} of focus "
                                      f"(round {p['round']} of {p['rounds']}). Notifications are back on.")
        if args.action == "skip":
            said = await timers.skip_pomodoro()
            return ToolResult.success(said or "No pomodoro running")
        if args.action == "status":
            return ToolResult.success(timers.pomodoro_status() or "No pomodoro running")
        t = await timers.start_pomodoro(args.work, args.short_break, args.long_break, args.rounds)
        total = args.rounds * args.work + (args.rounds - 1) * args.short_break
        return ToolResult.success(
            f"Pomodoro started: {args.rounds} rounds of {fmt_duration(args.work * 60)} with "
            f"{fmt_duration(args.short_break * 60)} breaks (a {fmt_duration(args.long_break * 60)} break every 4th). "
            f"Round 1 until {datetime.fromtimestamp(t.ends_at):%H:%M}; about {fmt_duration(total * 60)} in all. "
            "Notifications are off while you work.")


def _todos(s) -> TodoList:
    return TodoList(s.config.paths.data_dir)


class DoNotDisturb(Tool):
    name = "do_not_disturb"
    description = ("Turn Do Not Disturb on or off: silences desktop notification pop-ups and NEXUS's own "
                   "notifications and small talk. Urgent reminders still come through.")
    category = "notifications"
    risk = RiskLevel.REVERSIBLE

    class Args(ToolArgs):
        on: bool = True

    async def run(self, args, ctx):
        from nexus.companion.timers import _swaync_dnd

        s = ctx.services
        s.config.notifications.muted = args.on
        proactive = s.extras.get("proactive")
        if proactive is not None:
            proactive.quiet_until = time.time() + 12 * 3600 if args.on else 0.0
        await _swaync_dnd(args.on, s)
        return ToolResult.success("Do Not Disturb is on: notification pop-ups and NEXUS's own chatter are silenced"
                                  if args.on else "Do Not Disturb is off: notifications will pop up again")


class AddTodo(Tool):
    name = "add_todo"
    description = "Add items to the user's to-do list ('add buy milk to my to-do list', 'I need to email Sam')."
    category = "productivity"
    risk = RiskLevel.REVERSIBLE

    class Args(ToolArgs):
        items: list[str] = Field(min_length=1, max_length=20, description="one entry per task")

    async def run(self, args, ctx):
        added = [_todos(ctx.services).add(t) for t in args.items if t.strip()]
        return ToolResult.success("Added " + "; ".join(f"#{t.id} {t.text}" for t in added))


class ListTodos(Tool):
    name = "list_todos"
    description = "Read the user's to-do list ('what's on my to-do list?', 'what do I still need to do?')."
    category = "productivity"
    risk = RiskLevel.READ_ONLY

    class Args(ToolArgs):
        include_done: bool = False

    async def run(self, args, ctx):
        todos = _todos(ctx.services).load()
        items = todos if args.include_done else [t for t in todos if not t.done]
        if not items:
            return ToolResult.success("The to-do list is empty")
        return ToolResult.success("\n".join(f"#{t.id} {'[done] ' if t.done else ''}{t.text}" for t in items),
                                  {"open": sum(not t.done for t in todos)})


class CompleteTodo(Tool):
    name = "complete_todo"
    description = ("Tick off or delete a to-do: which = its #number or words from it. action 'done' (default), "
                   "'remove' (delete it), or 'clear_done' (delete everything ticked off).")
    category = "productivity"
    risk = RiskLevel.REVERSIBLE

    class Args(ToolArgs):
        which: str = Field("", max_length=200)
        action: Literal["done", "remove", "clear_done"] = "done"

    async def run(self, args, ctx):
        todos = _todos(ctx.services)
        if args.action == "clear_done":
            return ToolResult.success(f"Removed {todos.clear_done()} finished items")
        hits = todos.match(args.which)
        if not hits:
            return ToolResult.failure(f"nothing on the list matches {args.which!r}")
        if len(hits) > 1:
            return ToolResult.failure("several items match, which one? " + "; ".join(f"#{t.id} {t.text}" for t in hits))
        done = todos.complete(args.which) if args.action == "done" else todos.remove(args.which)
        left = len(todos.open())
        verb = "Ticked off" if args.action == "done" else "Removed"
        return ToolResult.success(f"{verb} #{done[0].id} {done[0].text}. {left} left on the list.")


class Calculate(Tool):
    name = "calculate"
    description = ("Exact arithmetic: ALWAYS use this for any maths instead of working it out yourself. Takes an "
                   "expression like '23*47', '15% of 80', 'sqrt(2)*10', '(3+4)^2', '2 to the power of 10'.")
    category = "productivity"
    risk = RiskLevel.READ_ONLY

    class Args(ToolArgs):
        expression: str = Field(min_length=1, max_length=300)

    async def run(self, args, ctx):
        try:
            value = calc.evaluate(args.expression)
        except calc.CalcError as exc:
            return ToolResult.failure(str(exc))
        return ToolResult.success(f"{args.expression.strip()} = {calc.pretty(value)}", {"value": value})


class ConvertUnits(Tool):
    name = "convert_units"
    description = ("Convert between units exactly: length, weight, volume, temperature (C/F/K), data sizes (MB, GiB), "
                   "time, speed, area, energy. e.g. value 5, from 'km', to 'miles'.")
    category = "productivity"
    risk = RiskLevel.READ_ONLY

    class Args(ToolArgs):
        value: float
        from_unit: str = Field(min_length=1, max_length=20)
        to_unit: str = Field(min_length=1, max_length=20)

    async def run(self, args, ctx):
        try:
            out = calc.convert(args.value, args.from_unit, args.to_unit)
        except calc.CalcError as exc:
            return ToolResult.failure(str(exc))
        return ToolResult.success(f"{calc.pretty(args.value)} {args.from_unit} = {calc.pretty(round(out, 6))} {args.to_unit}")


async def _pactl(*args: str) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec("pactl", *args, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.STDOUT)
    out, _ = await asyncio.wait_for(proc.communicate(), 5)
    return proc.returncode or 0, out.decode(errors="replace").strip()


async def mic_state() -> tuple[bool, int] | None:
    """(muted, volume %) of the default microphone, or None without pactl."""
    if not shutil.which("pactl"):
        return None
    rc1, mute = await _pactl("get-source-mute", "@DEFAULT_SOURCE@")
    rc2, vol = await _pactl("get-source-volume", "@DEFAULT_SOURCE@")
    if rc1 or rc2:
        return None
    m = re.search(r"(\d+)%", vol)
    return mute.endswith("yes"), int(m.group(1)) if m else 0


class Microphone(Tool):
    name = "microphone"
    description = ("The microphone itself (system level): 'status', 'unmute', 'mute', or 'volume' with percent. "
                   "For 'is my mic muted', 'turn my mic up'. (To make NEXUS stop listening use its mute instead.)")
    category = "system"
    risk = RiskLevel.REVERSIBLE

    class Args(ToolArgs):
        action: Literal["status", "unmute", "mute", "volume"] = "status"
        percent: int = Field(50, ge=5, le=100)

    def available(self, s):
        return (shutil.which("pactl") is not None, "pactl not installed")

    async def run(self, args, ctx):
        if args.action in ("unmute", "mute"):
            await _pactl("set-source-mute", "@DEFAULT_SOURCE@", "1" if args.action == "mute" else "0")
        elif args.action == "volume":
            await _pactl("set-source-volume", "@DEFAULT_SOURCE@", f"{args.percent}%")
        state = await mic_state()
        if state is None:
            return ToolResult.failure("couldn't read the microphone")
        muted, vol = state
        return ToolResult.success(f"Microphone {'MUTED' if muted else 'on'}, volume {vol}%")


class VoiceCredits(Tool):
    name = "voice_credits"
    description = "How many ElevenLabs cloud-voice credits (characters) are left this month."
    category = "productivity"
    risk = RiskLevel.READ_ONLY

    def available(self, s):
        return (s.config.voice.tts.engine == "elevenlabs", "the cloud voice isn't in use")

    async def run(self, args, ctx):
        voice = ctx.services.extras.get("voice")
        tts = getattr(voice, "tts", None)
        if tts is None or not hasattr(tts, "credits"):
            return ToolResult.failure("the cloud voice isn't active right now")
        c = await tts.credits(refresh=True)
        resets = f", resets {datetime.fromtimestamp(c['resets']):%d %b}" if c.get("resets") else ""
        est = " (estimated from what NEXUS has sent this month)" if c["source"] == "estimate" else ""
        minutes = c["left"] / 900  # ~900 characters per spoken minute
        return ToolResult.success(f"{c['left']:,} of {c['limit']:,} characters left, about {minutes:.0f} min of speech"
                                  f"{resets}{est}", c)


class CloudUsage(Tool):
    name = "cloud_usage"
    description = ("How much the optional cloud AI models (Kimi, OpenRouter, Anthropic…) have been used and cost "
                   "this month, and the monthly spending limit.")
    category = "productivity"
    risk = RiskLevel.READ_ONLY

    def available(self, s):
        return (bool(s.config.ai.cloud), "no cloud models are set up")

    async def run(self, args, ctx):
        usage = getattr(ctx.services.provider, "usage", None)
        if usage is None:
            return ToolResult.failure("cloud models aren't active")
        u = usage.load()
        limit = ctx.services.config.ai.cloud_monthly_limit_usd
        cap = "no limit" if limit < 0 else f"limit ${limit:.2f}"
        models = ", ".join(f"{m} ${v['usd']:.2f}" for m, v in sorted(u.get("by_model", {}).items(), key=lambda kv: -kv[1]["usd"]))
        return ToolResult.success(f"${u['usd']:.2f} spent on {u['calls']} cloud requests in {u['month']} ({cap})"
                                  + (f": {models}" if models else ""), u)


class VoiceEffect(Tool):
    name = "voice_effect"
    description = ("Put an effect on NEXUS's own voice, for the current mode: 'radio' (walkie-talkie), 'reverb' (a room), "
                   "'jarvis' (a metallic AI sheen), 'helmet' (muffled), or 'none' to turn it off.")
    category = "productivity"
    risk = RiskLevel.REVERSIBLE

    class Args(ToolArgs):
        effect: Literal["none", "radio", "reverb", "jarvis", "helmet"]

    async def run(self, args, ctx):
        from nexus.core.config import save_user_settings

        s = ctx.services
        value = "" if args.effect == "none" else args.effect
        s.config.voice.tts.effect = value
        changes: dict = {"voice": {"tts": {"effect": value}}}
        mode = s.config.modes.current
        if mode in ("cute", "normal"):
            getattr(s.config.modes, mode).effect = value
            changes["modes"] = {mode: {"effect": value}}
        try:
            await asyncio.to_thread(save_user_settings, changes, s.config.paths.config_file)
        except Exception:
            pass
        return ToolResult.success("Voice effect off" if not value else f"Voice effect: {value}"
                                  + (f" (for {mode} mode)" if mode else ""))
