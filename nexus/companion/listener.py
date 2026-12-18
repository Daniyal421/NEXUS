"""Hears desktop notifications (D-Bus Notify calls) via `busctl --user monitor`.

Kept in memory only (a bounded ring), never written to disk. Codes and secrets
are redacted before anything else sees them. NEXUS's own notifications are ignored.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import time
from collections import deque
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from nexus.core.events import Event
from nexus.security.secrets import contains_secret

if TYPE_CHECKING:
    from nexus.app.services import Services

log = logging.getLogger("nexus.companion")

MATCH = "type='method_call',interface='org.freedesktop.Notifications',member='Notify'"
_CODE = re.compile(r"\b(?:\d[ -]?){4,8}\b")
_OTP_HINT = re.compile(r"\b(code|otp|verification|passcode|2fa|one[- ]time|security code|login)\b", re.I)
_TAGS = re.compile(r"<[^>]+>")


@dataclass(slots=True)
class Seen:
    app: str
    title: str
    body: str
    at: float = field(default_factory=time.time)
    urgency: int = 1

    def line(self) -> str:
        ago = int((time.time() - self.at) // 60)
        when = "just now" if ago < 1 else f"{ago} min ago" if ago < 90 else f"{ago // 60} h ago"
        return f"[{when}] {self.app}: {self.title}" + (f" — {self.body}" if self.body else "")


def redact(text: str) -> str:
    text = _TAGS.sub("", text).strip()
    if contains_secret(text):
        return "[hidden: looked like a secret]"
    if _OTP_HINT.search(text):
        text = _CODE.sub("[code hidden]", text)
    return text


def parse(line: str) -> Seen | None:
    try:
        msg = json.loads(line)
        data = msg["payload"]["data"]
        app, _rid, _icon, summary, body = data[:5]
        hints = data[6] if len(data) > 6 and isinstance(data[6], dict) else {}
        urgency = int(hints.get("urgency", {}).get("data", 1)) if isinstance(hints.get("urgency"), dict) else 1
    except (ValueError, KeyError, TypeError, IndexError):
        return None
    return Seen(str(app or "unknown")[:60], redact(str(summary))[:200], redact(str(body))[:400], urgency=urgency)


class NotificationListener:
    def __init__(self, services: "Services", size: int = 200) -> None:
        self.s = services
        self.items: deque[Seen] = deque(maxlen=size)
        self._proc: asyncio.subprocess.Process | None = None
        self._task: asyncio.Task | None = None

    @property
    def available(self) -> bool:
        return shutil.which("busctl") is not None

    async def start(self) -> None:
        if not self.available:
            log.info("busctl not found; notification listening off")
            return
        self._task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        backoff = 2.0
        while True:
            try:
                self._proc = await asyncio.create_subprocess_exec(
                    "busctl", "--user", "monitor", "--json=short", "--match", MATCH,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                    limit=32 * 1024 * 1024,  # notifications with images (album art) are huge single lines
                )
                assert self._proc.stdout
                log.info("Listening for desktop notifications")
                async for raw in self._proc.stdout:
                    backoff = 2.0
                    seen = parse(raw.decode("utf-8", "replace"))
                    if seen is None or seen.app.casefold() in ("nexus", "nexus test"):
                        continue
                    self.items.append(seen)
                    await self.s.bus.publish(Event("desktop.notification", {
                        "app": seen.app, "title": seen.title, "body": seen.body, "urgency": seen.urgency,
                    }, source="listener"))
                await self._proc.wait()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("Notification listener stopped: %s", exc)
                if self._proc and self._proc.returncode is None:
                    self._proc.kill()
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60)

    def since(self, seconds: float) -> list[Seen]:
        cutoff = time.time() - seconds
        return [n for n in self.items if n.at >= cutoff]

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
        if self._proc and self._proc.returncode is None:
            self._proc.terminate()
