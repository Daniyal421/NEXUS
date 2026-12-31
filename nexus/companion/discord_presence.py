"""Discord Rich Presence: "Using NEXUS · Listening / Thinking / Speaking". Off by default.

It never shows what you said or what NEXUS answered: only its state. Talks to the Discord app on
this computer over its local IPC socket; nothing goes to the internet from NEXUS. Needs a Discord
application ID (create one, free, at discord.com/developers → New Application; the name you give it
is what friends see), set as ``[companion] discord_client_id``.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import struct
import time
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

from nexus.core.events import EventType

if TYPE_CHECKING:
    from nexus.app.services import Services

log = logging.getLogger("nexus.discord")

STATES = {"listening": "Listening", "processing": "Thinking", "thinking": "Thinking", "speaking": "Speaking",
          "executing": "Working on something", "awaiting_approval": "Waiting for the OK", "idle": "Standing by"}


def socket_candidates() -> list[Path]:
    base = [os.environ.get("XDG_RUNTIME_DIR", ""), os.environ.get("TMPDIR", ""), "/tmp"]
    found = []
    for b in filter(None, base):
        for sub in ("", "app/com.discordapp.Discord", "snap.discord", ".flatpak/dev.vencord.Vesktop/xdg-run"):
            for i in range(10):
                p = Path(b) / sub / f"discord-ipc-{i}"
                if p.exists():
                    found.append(p)
    return found


def frame(op: int, payload: dict) -> bytes:
    data = json.dumps(payload).encode()
    return struct.pack("<II", op, len(data)) + data


class DiscordPresence:
    def __init__(self, services: "Services", client_id: str) -> None:
        self.s = services
        self.client_id = client_id
        self.reader: asyncio.StreamReader | None = None
        self.writer: asyncio.StreamWriter | None = None
        self.started = int(time.time())
        self._last = ""
        self._last_sent = 0.0
        self._unsub = None
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        self._unsub = self.s.bus.subscribe(EventType.STATE_CHANGED, self._on_state)
        self._task = asyncio.create_task(self._push("idle"))

    async def stop(self) -> None:
        if self._unsub:
            self._unsub()
        if self.writer:
            try:
                await self._send(1, {"cmd": "SET_ACTIVITY", "args": {"pid": os.getpid()}, "nonce": uuid.uuid4().hex})
                self.writer.close()
            except Exception:
                pass
            self.writer = None

    async def _connect(self) -> bool:
        if self.writer and not self.writer.is_closing():
            return True
        for path in socket_candidates():
            try:
                self.reader, self.writer = await asyncio.wait_for(asyncio.open_unix_connection(str(path)), 2)
                await self._send(0, {"v": 1, "client_id": self.client_id})
                await self._read()
                return True
            except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError):
                self.writer = None
        return False

    async def _send(self, op: int, payload: dict) -> None:
        assert self.writer
        self.writer.write(frame(op, payload))
        await self.writer.drain()

    async def _read(self) -> dict:
        assert self.reader
        head = await asyncio.wait_for(self.reader.readexactly(8), 3)
        _, n = struct.unpack("<II", head)
        return json.loads(await self.reader.readexactly(n))

    def _on_state(self, e) -> None:
        state = str(e.payload.get("state", "idle"))
        if state != self._last:
            asyncio.get_running_loop().create_task(self._push(state))

    async def _push(self, state: str) -> None:
        self._last = state
        await asyncio.sleep(max(0.0, 15 - (time.monotonic() - self._last_sent)) if self._last_sent else 0)  # Discord rate limit
        if self._last != state:
            return  # a newer state superseded this one
        if not await self._connect():
            return
        activity = {"details": f"Using {self.s.config.general.assistant_name}", "state": STATES.get(state, "Standing by"),
                    "timestamps": {"start": self.started}}
        try:
            await self._send(1, {"cmd": "SET_ACTIVITY", "args": {"pid": os.getpid(), "activity": activity},
                                 "nonce": uuid.uuid4().hex})
            await self._read()
            self._last_sent = time.monotonic()
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError) as exc:
            log.debug("Discord presence failed: %s", exc)
            self.writer = None
