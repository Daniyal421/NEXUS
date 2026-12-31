"""Notices when the system microphone gets muted (a mute key, a mixer, a reboot), so NEXUS
can say why it isn't hearing you instead of silently ignoring "Nexus".

Event-driven: `pactl subscribe` reports source changes; only then is the mute state read.
"""
from __future__ import annotations

import asyncio
import logging
import shutil
from typing import TYPE_CHECKING

from nexus.core.events import Event
from nexus.core.process import die_with_parent

if TYPE_CHECKING:
    from nexus.app.services import Services

log = logging.getLogger("nexus.mic")


class MicWatcher:
    def __init__(self, services: "Services") -> None:
        self.s = services
        self.muted: bool | None = None
        self.volume = 0
        self._task: asyncio.Task | None = None
        self._proc: asyncio.subprocess.Process | None = None

    async def start(self) -> None:
        if not shutil.which("pactl"):
            return
        await self.check()
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
        if self._proc and self._proc.returncode is None:
            self._proc.kill()

    async def check(self) -> None:
        from nexus.tools.productivity import mic_state

        try:
            state = await mic_state()
        except (OSError, asyncio.TimeoutError):
            return
        if state is None:
            return
        muted, self.volume = state
        if muted == self.muted:
            return
        first = self.muted is None
        self.muted = muted
        if muted:
            log.warning("The system microphone is muted: NEXUS can't hear the wake word")
        elif not first:
            log.info("Microphone unmuted")
        await self.s.bus.publish(Event("mic.muted", {"muted": muted, "volume": self.volume}, source="mic"))
        if muted and self.s.notifications is not None and self.s.config.voice.enabled:
            await self.s.notifications.notify("Microphone is muted", "NEXUS can't hear you. Unmute it (or ask me to in the panel).",
                                              priority="high", source="mic", speak=False)

    async def _run(self) -> None:
        backoff = 2.0
        while True:
            try:
                self._proc = await asyncio.create_subprocess_exec(
                    "pactl", "subscribe", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                    preexec_fn=die_with_parent)
                assert self._proc.stdout
                pending: asyncio.Task | None = None
                async for raw in self._proc.stdout:
                    line = raw.decode(errors="replace")
                    if "'change' on source" in line or "'change' on server" in line:
                        backoff = 2.0
                        if pending is None or pending.done():  # coalesce bursts of events
                            pending = asyncio.create_task(self._debounced())
                await self._proc.wait()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.debug("pactl subscribe stopped: %s", exc)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60)

    async def _debounced(self) -> None:
        await asyncio.sleep(0.3)
        await self.check()
