"""Discord presence: correct IPC framing, handshake then SET_ACTIVITY with the state only."""
from __future__ import annotations

import asyncio
import json
import struct

from nexus.companion import discord_presence as D
from tests.helpers import FakeProvider, make_services


def test_handshake_and_activity(tmp_path, monkeypatch):
    sock = tmp_path / "discord-ipc-0"
    got = []

    async def go():
        async def handle(reader, writer):
            while True:
                try:
                    op, n = struct.unpack("<II", await reader.readexactly(8))
                except asyncio.IncompleteReadError:
                    return
                got.append((op, json.loads(await reader.readexactly(n))))
                writer.write(D.frame(1, {"evt": "READY"} if op == 0 else {"cmd": "SET_ACTIVITY"}))
                await writer.drain()

        server = await asyncio.start_unix_server(handle, str(sock))
        monkeypatch.setattr(D, "socket_candidates", lambda: [sock])
        p = D.DiscordPresence(make_services(FakeProvider([])), "1234567890")
        await p._push("speaking")
        await p.stop()
        server.close()

    asyncio.run(go())
    assert got[0] == (0, {"v": 1, "client_id": "1234567890"})
    activity = got[1][1]["args"]["activity"]
    assert activity["state"] == "Speaking" and activity["details"] == "Using NEXUS"
    assert set(activity) == {"details", "state", "timestamps"}  # nothing about the conversation
