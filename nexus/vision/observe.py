"""Screen-watch sessions: "tell me when the export finishes", "watch for an error".

Opt-in and short-lived: every session has an interval and an expiry (at most 2 hours), shows "👁 watching"
in the panel the whole time, and stops by itself. Each look is a screenshot that is OCR'd (or, if you
asked a question, shown to the local vision model) and deleted straight away; nothing is kept.
Sensitive windows (password managers, banking, private browsing) and the apps in
``vision.observe_excluded_apps`` are skipped, not captured.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from nexus.core.events import Event

if TYPE_CHECKING:
    from nexus.app.services import Services

log = logging.getLogger("nexus.observe")
MAX_MINUTES = 120


@dataclass
class Session:
    goal: str
    look_for: list[str]
    question: str
    interval: float
    ends_at: float
    looks: int = 0
    skipped: int = 0
    started: float = field(default_factory=time.time)


def matches(text: str, words: list[str]) -> str | None:
    low = text.casefold()
    for w in words:
        if w and re.search(rf"(?<!\w){re.escape(w.casefold())}(?!\w)", low):
            return w
    return None


class Observer:
    def __init__(self, services: "Services") -> None:
        self.s = services
        self.session: Session | None = None
        self._task: asyncio.Task | None = None

    @property
    def on(self) -> bool:
        return self.session is not None and self._task is not None and not self._task.done()

    async def start(self, goal: str, look_for: list[str], question: str, interval: float, minutes: float) -> Session:
        await self.stop(quiet=True)
        minutes = min(max(minutes, 1), MAX_MINUTES)
        self.session = Session(goal, [w.strip() for w in look_for if w.strip()], question.strip(),
                               max(interval, 120 if question.strip() else 10), time.time() + minutes * 60)
        self._task = asyncio.create_task(self._loop(self.session), name="observe")
        await self._announce()
        return self.session

    async def stop(self, *, quiet: bool = False, reason: str = "") -> None:
        task, self._task = self._task, None
        if task and task is not asyncio.current_task():
            task.cancel()
        was, self.session = self.session, None
        if was:
            await self._announce()
            if reason and not quiet:
                await self._tell(reason)

    async def _announce(self) -> None:
        sess = self.session
        await self.s.bus.publish(Event("observe.changed", {
            "on": sess is not None, "goal": sess.goal if sess else "",
            "ends_at": round(sess.ends_at * 1000) if sess else 0}, source="observe"))

    async def _tell(self, text: str) -> None:
        if self.s.notifications is not None:
            await self.s.notifications.notify("NEXUS screen watch", text, priority="high", source="observe", speak=False)
        await self.s.bus.publish(Event("voice.say", {"text": text}, source="observe"))

    async def _skip_reason(self) -> str | None:
        p = self.s.perception
        title, app = "", ""
        if self.s.desktop and self.s.desktop.available:
            try:
                w = await asyncio.wait_for(self.s.desktop.active_window(), 2)
                title, app = (w.title, w.app_class) if w else ("", "")
            except Exception:
                pass
        if p is not None and p.looks_sensitive(title):
            return "sensitive window"
        from nexus.companion.proactive import quiet_app

        class _W:
            app_class, title = app, ""

        if quiet_app(_W, self.s.config.vision.observe_excluded_apps):
            return f"{app} is excluded"
        return None

    async def _loop(self, sess: Session) -> None:
        p = self.s.perception
        try:
            while time.time() < sess.ends_at:
                await asyncio.sleep(sess.interval)
                if self.session is not sess:
                    return
                if await self._skip_reason():
                    sess.skipped += 1
                    continue
                cap = await p.capture("screen")
                try:
                    sess.looks += 1
                    if sess.question:
                        res = await p.analyse(cap.path, sess.question + " Answer YES or NO first, then one short sentence.")
                        answer = (res.get("description") or "").strip()
                        if re.match(r"\W*yes\b", answer, re.I):
                            await self.stop(reason=f"{sess.goal}: {answer[3:].strip(' .,:-') or 'it happened'}.")
                            return
                    if sess.look_for:
                        lines = await p.ocr(cap.path)
                        hit = matches(" ".join(l["text"] for l in lines), sess.look_for)
                        if hit:
                            await self.stop(reason=f"{sess.goal}: I can see “{hit}” on your screen now.")
                            return
                finally:
                    cap.discard()  # never keep screenshots
            await self.stop(reason=f"I stopped watching the screen for “{sess.goal}”; the time ran out ({sess.looks} looks).")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("Screen watch failed: %s", exc)
            await self.stop(reason=f"I had to stop watching the screen: {exc}")
