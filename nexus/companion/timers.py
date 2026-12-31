"""Timers (to the second), focus sessions and a small to-do list.

Timers survive a restart (saved to the data dir); one that ran out while NEXUS was
off rings as soon as it's back if it's less than 10 minutes late. When a timer
rings NEXUS shows a notification and says it. Focus sessions are timers that also
silence NEXUS's own small talk, its notifications and swaync's (Do Not Disturb),
and undo all of that when they end.
"""
from __future__ import annotations

import asyncio
import json
import logging
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from nexus.core.events import Event

if TYPE_CHECKING:
    from nexus.app.services import Services

log = logging.getLogger("nexus.timers")


def fmt_duration(seconds: float) -> str:
    """125 → '2 min 5 s', 3600 → '1 h', 45 → '45 s'."""
    s = max(0, int(round(seconds)))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    parts = [f"{h} h"] * bool(h) + [f"{m} min"] * bool(m) + [f"{sec} s"] * bool(sec and h == 0)
    return " ".join(parts) or "0 s"


@dataclass
class Timer:
    id: int
    label: str
    ends_at: float  # epoch seconds
    seconds: float
    kind: str = "timer"  # timer | focus | stopwatch (a stopwatch's ends_at is when it started)
    paused_left: float | None = None  # seconds left while paused (stopwatch: seconds elapsed)

    @property
    def remaining(self) -> float:
        if self.paused_left is not None:
            return self.paused_left
        return max(0.0, self.ends_at - time.time())

    @property
    def elapsed(self) -> float:
        if self.paused_left is not None:
            return self.paused_left
        return max(0.0, time.time() - self.ends_at)

    def describe(self) -> str:
        if self.kind == "stopwatch":
            name = f"{self.label} stopwatch" if self.label else "stopwatch"
            return f"#{self.id} {name}: {fmt_duration(self.elapsed)}" + (" (paused)" if self.paused_left is not None else "")
        what = "focus session" if self.kind == "focus" else (f"{self.label} timer" if self.label else "timer")
        return f"#{self.id} {what}: {fmt_duration(self.remaining)} left" + (" (paused)" if self.paused_left is not None else "")


@dataclass
class Todo:
    id: int
    text: str
    done: bool = False
    created: float = field(default_factory=time.time)
    done_at: float | None = None


class Timers:
    def __init__(self, services: "Services") -> None:
        self.s = services
        self.items: dict[int, Timer] = {}
        self._tasks: dict[int, asyncio.Task] = {}
        self._next = 1
        self.path = Path(services.config.paths.data_dir) / "timers.json"
        self.focus_saved: dict[str, Any] | None = None
        self.last_rung: Timer | None = None  # for "snooze"
        # a pomodoro run: {round, rounds, work, short, long, every, focused}; its phases are a
        # "focus" timer (work, Do Not Disturb on) and a "break" timer
        self.pomodoro: dict[str, Any] | None = None

    # ── lifecycle ────────────────────────────────────────────────────────
    async def start(self) -> None:
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            data = {}
        self.focus_saved = data.get("focus_saved")
        self.pomodoro = data.get("pomodoro")
        for raw in data.get("timers", []):
            try:
                t = Timer(**raw)
            except TypeError:
                continue
            if t.kind != "stopwatch" and t.paused_left is None and t.ends_at < time.time() - 600:
                if t.kind == "focus":
                    await self._end_focus()
                if t.kind in ("focus", "break"):
                    self.pomodoro = None  # the run went stale while NEXUS was off
                continue  # too stale to ring
            self.items[t.id] = t
            self._next = max(self._next, t.id + 1)
            self._schedule(t)
        await self._changed(save=False)

    async def stop(self) -> None:
        for task in self._tasks.values():
            task.cancel()
        self._tasks.clear()

    # ── timers ───────────────────────────────────────────────────────────
    async def add(self, seconds: float, label: str = "", kind: str = "timer") -> Timer:
        t = Timer(self._next, label.strip()[:60], time.time() + seconds, seconds, kind)
        self._next += 1
        self.items[t.id] = t
        self._schedule(t)
        await self._changed()
        return t

    def find(self, which: str | int | None) -> list[Timer]:
        if which in (None, "", "all"):
            return list(self.items.values())
        if isinstance(which, int) or str(which).lstrip("#").isdigit():
            t = self.items.get(int(str(which).lstrip("#")))
            return [t] if t else []
        q = str(which).casefold()
        return [t for t in self.items.values() if q in t.label.casefold() or (q.startswith("focus") and t.kind == "focus")]

    async def cancel(self, which: str | int | None) -> list[Timer]:
        gone = self.find(which)
        for t in gone:
            self.items.pop(t.id, None)
            task = self._tasks.pop(t.id, None)
            if task:
                task.cancel()
            if t.kind == "focus":
                await self._end_focus()
        if gone and not any(t.kind in ("focus", "break") for t in self.items.values()):
            self.pomodoro = None  # its current phase was stopped
        if gone:
            await self._changed()
        return gone

    def list(self) -> list[Timer]:
        return sorted(self.items.values(), key=lambda t: (t.kind == "stopwatch", t.ends_at))

    def timers(self, which: str | int | None) -> list[Timer]:
        return [t for t in self.find(which) if t.kind != "stopwatch"]

    async def pause(self, which: str | int | None) -> list[Timer]:
        done = []
        for t in self.find(which):
            if t.paused_left is None:
                t.paused_left = t.elapsed if t.kind == "stopwatch" else t.remaining
                task = self._tasks.pop(t.id, None)
                if task:
                    task.cancel()
                done.append(t)
        if done:
            await self._changed()
        return done

    async def resume(self, which: str | int | None) -> list[Timer]:
        done = []
        for t in self.find(which):
            if t.paused_left is not None:
                left, t.paused_left = t.paused_left, None
                t.ends_at = time.time() - left if t.kind == "stopwatch" else time.time() + left
                self._schedule(t)
                done.append(t)
        if done:
            await self._changed()
        return done

    async def snooze(self, seconds: float = 300) -> Timer | None:
        """Ring the timer that just went off again in a few minutes."""
        last, self.last_rung = self.last_rung, None
        if last is None or last.kind == "focus":
            return None
        return await self.add(seconds, last.label)

    async def stopwatch(self, label: str = "") -> Timer:
        t = Timer(self._next, label.strip()[:60], time.time(), 0, "stopwatch")
        self._next += 1
        self.items[t.id] = t
        await self._changed()
        return t

    def _schedule(self, t: Timer) -> None:
        if t.kind == "stopwatch" or t.paused_left is not None:
            return

        async def wait() -> None:
            try:
                await asyncio.sleep(t.remaining)
                await self._ring(t)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Timer %s failed to ring", t.id)

        self._tasks[t.id] = asyncio.create_task(wait())

    async def _ring(self, t: Timer) -> None:
        self.items.pop(t.id, None)
        self._tasks.pop(t.id, None)
        if t.kind in ("focus", "break") and self.pomodoro is not None:
            if t.kind == "focus":
                await self._end_focus()
            title, text = await self._pomodoro_next(t)
        elif t.kind == "focus":
            await self._end_focus()
            title, text = "Focus session done", f"Focus session's over, {fmt_duration(t.seconds)} done. Nice work! Take a little break."
        else:
            name = f"{t.label} timer" if t.label else "timer"
            title, text = f"⏱ {name.capitalize()} done", f"Ding! Your {name} is done. Say snooze for five more minutes."
        self.last_rung = t
        log.info("Timer #%s rang (%s)", t.id, t.label or t.kind)
        await self._changed()
        if self.s.notifications is not None:
            await self.s.notifications.notify(title, f"{fmt_duration(t.seconds)} {t.label}".strip(),
                                              priority="critical", source="timer", speak=False)
        await self.s.bus.publish(Event("voice.say", {"text": text}, source="timers"))
        await self.s.bus.publish(Event("timer.rang", {"id": t.id, "label": t.label, "kind": t.kind}, source="timers"))

    async def _changed(self, save: bool = True) -> None:
        if save:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps({"timers": [asdict(t) for t in self.items.values()],
                                                 "focus_saved": self.focus_saved, "pomodoro": self.pomodoro}))
            except OSError:
                log.warning("Couldn't save timers")
        await self.s.bus.publish(Event("timers.changed", {"items": [
            {"id": t.id, "label": t.label or ("Focus" if t.kind == "focus" else "Break" if t.kind == "break" else "Timer"), "kind": t.kind,
             "ends_at": round(t.ends_at * 1000), "seconds": t.seconds,
             "paused_left": None if t.paused_left is None else round(t.paused_left)} for t in self.list()]}, source="timers"))

    # ── focus ────────────────────────────────────────────────────────────
    async def start_focus(self, minutes: float, label: str = "") -> Timer:
        await self.cancel("focus")
        cfg = self.s.config
        self.focus_saved = {"notifications_muted": cfg.notifications.muted}
        cfg.notifications.muted = True
        proactive = self.s.extras.get("proactive")
        if proactive is not None:
            proactive.quiet_until = time.time() + minutes * 60
        await _swaync_dnd(True, self.s)
        return await self.add(minutes * 60, label or "Focus", kind="focus")

    # ── pomodoro ─────────────────────────────────────────────────────────
    async def start_pomodoro(self, work: float = 25, short: float = 5, long: float = 15,
                             rounds: int = 4, every: int = 4) -> Timer:
        """Work rounds with breaks between them: a long break after every ``every``-th round."""
        await self.stop_pomodoro()
        self.pomodoro = {"round": 1, "rounds": max(1, rounds), "work": work, "short": short, "long": long,
                         "every": max(1, every), "focused": 0.0, "started": time.time()}
        return await self.start_focus(work, self._pomodoro_label("work"))

    def _pomodoro_label(self, phase: str) -> str:
        p = self.pomodoro or {}
        return f"{'Pomodoro' if phase == 'work' else 'Break'} {p.get('round', 1)}/{p.get('rounds', 1)}"

    async def _pomodoro_next(self, t: Timer) -> tuple[str, str]:
        """The phase that just ended → start the next one; returns (title, what to say)."""
        p = self.pomodoro
        assert p is not None
        if t.kind == "focus":
            p["focused"] = p.get("focused", 0.0) + t.seconds
            if p["round"] >= p["rounds"]:
                self.pomodoro = None
                total = fmt_duration(p["focused"])
                return ("🍅 Pomodoro complete",
                        f"That's all {p['rounds']} rounds done, {total} of focus. Excellent work. Take a proper break.")
            long_break = p["round"] % p["every"] == 0
            minutes = p["long"] if long_break else p["short"]
            await self.add(minutes * 60, self._pomodoro_label("break"), kind="break")
            return (f"🍅 Round {p['round']} done",
                    f"Round {p['round']} of {p['rounds']} done. {'Long' if long_break else 'Short'} break: "
                    f"{fmt_duration(minutes * 60)}. Stretch, get some water.")
        p["round"] += 1
        await self.start_focus(p["work"], self._pomodoro_label("work"))
        return (f"🍅 Round {p['round']} starts",
                f"Break's over. Round {p['round']} of {p['rounds']}: {fmt_duration(p['work'] * 60)} of focus, starting now.")

    async def skip_pomodoro(self) -> str:
        """End the current phase now and move on to the next one."""
        current = next((t for t in self.items.values() if t.kind in ("focus", "break")), None)
        if self.pomodoro is None or current is None:
            return ""
        self.items.pop(current.id, None)
        task = self._tasks.pop(current.id, None)
        if task:
            task.cancel()
        if current.kind == "focus":
            await self._end_focus()
            current.seconds = max(0.0, current.seconds - current.remaining)  # count only the time actually focused
        _, text = await self._pomodoro_next(current)
        await self._changed()
        return text

    async def stop_pomodoro(self) -> dict[str, Any] | None:
        p, self.pomodoro = self.pomodoro, None
        for t in [t for t in self.items.values() if t.kind in ("focus", "break")]:
            await self.cancel(t.id)
        return p

    def pomodoro_status(self) -> str:
        p = self.pomodoro
        current = next((t for t in self.items.values() if t.kind in ("focus", "break")), None)
        if p is None or current is None:
            return ""
        phase = "focus" if current.kind == "focus" else "break"
        return (f"Round {p['round']} of {p['rounds']}, {phase}: {fmt_duration(current.remaining)} left"
                + (" (paused)" if current.paused_left is not None else "")
                + f". {fmt_duration(p.get('focused', 0.0))} focused so far.")

    async def _end_focus(self) -> None:
        saved, self.focus_saved = self.focus_saved, None
        if saved is None:
            return
        self.s.config.notifications.muted = bool(saved.get("notifications_muted", False))
        proactive = self.s.extras.get("proactive")
        if proactive is not None:
            proactive.quiet_until = 0.0
        await _swaync_dnd(False, self.s)


async def _swaync_dnd(on: bool, services=None) -> None:
    """Desktop Do Not Disturb: the session's backend (swaync on Hyprland, the notification
    inhibit on KDE), or swaync-client directly when there's no backend."""
    desktop = getattr(services, "desktop", None)
    if desktop is not None and hasattr(desktop, "do_not_disturb"):
        try:
            await desktop.do_not_disturb(on)
        except Exception:
            pass
        return
    if not shutil.which("swaync-client"):
        return
    try:
        proc = await asyncio.create_subprocess_exec("swaync-client", "-dn" if on else "-df",
                                                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        await asyncio.wait_for(proc.wait(), 5)
    except (OSError, asyncio.TimeoutError):
        pass


class TodoList:
    """A plain to-do list kept in the data dir (todos.json)."""

    def __init__(self, data_dir: Path) -> None:
        self.path = Path(data_dir) / "todos.json"

    def load(self) -> list[Todo]:
        try:
            return [Todo(**t) for t in json.loads(self.path.read_text())]
        except (OSError, ValueError, TypeError):
            return []

    def save(self, items: list[Todo]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps([asdict(t) for t in items], indent=1))

    def add(self, text: str) -> Todo:
        items = self.load()
        t = Todo(max((i.id for i in items), default=0) + 1, text.strip()[:300])
        self.save(items + [t])
        return t

    def open(self) -> list[Todo]:
        return [t for t in self.load() if not t.done]

    def match(self, which: str) -> list[Todo]:
        items = self.open()
        w = which.strip().lstrip("#")
        if w.isdigit():
            return [t for t in items if t.id == int(w)]
        q = w.casefold()
        exact = [t for t in items if t.text.casefold() == q]
        return exact or [t for t in items if q in t.text.casefold()]

    def complete(self, which: str) -> list[Todo]:
        hits = {t.id for t in self.match(which)}
        if len(hits) != 1:
            return [t for t in self.load() if t.id in hits]
        items = self.load()
        for t in items:
            if t.id in hits:
                t.done, t.done_at = True, time.time()
        self.save(items)
        return [t for t in items if t.id in hits]

    def remove(self, which: str) -> list[Todo]:
        hits = {t.id for t in self.match(which)}
        if len(hits) != 1:
            return []
        items = self.load()
        self.save([t for t in items if t.id not in hits])
        return [t for t in items if t.id in hits]

    def clear_done(self) -> int:
        items = self.load()
        keep = [t for t in items if not t.done]
        self.save(keep)
        return len(items) - len(keep)
