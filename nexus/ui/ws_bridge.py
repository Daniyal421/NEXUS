"""WebSocket relay for front ends that can't open Unix sockets (the KDE Plasma widget).

QML in a Plasma widget can speak WebSocket but not to a Unix socket, so this relays
ws://127.0.0.1:<port> to the shell socket ($XDG_RUNTIME_DIR/nexus/shell.sock), message
for message. The protocol is exactly the shell's: the widget is just another front end.

Locked down, because a TCP port on localhost is reachable by every local user:
  * bound to 127.0.0.1 only, never another interface;
  * the first message must carry a random per-run token, kept in
    $XDG_RUNTIME_DIR/nexus/ws.json (mode 0600: only this user can read it);
  * the connecting process must belong to this user (checked in /proc/net/tcp);
  * browsers are refused (any http(s) Origin), so a web page can't reach it.
Off unless the desktop is KDE or `ui.websocket_bridge = "on"`.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import secrets
from pathlib import Path
from typing import Any

from nexus.core.paths import runtime_dir

log = logging.getLogger("nexus.ui.ws")

TOKEN_TIMEOUT = 5.0


def info_path() -> Path:
    return runtime_dir() / "ws.json"


def tcp_peer_uid(local_port: int, peer_port: int, table: str = "/proc/net/tcp") -> int | None:
    """uid owning the 127.0.0.1:peer_port end of a connection to 127.0.0.1:local_port."""
    want_local = f"0100007F:{peer_port:04X}"
    want_remote = f"0100007F:{local_port:04X}"
    try:
        lines = Path(table).read_text().splitlines()[1:]
    except OSError:
        return None
    for line in lines:
        f = line.split()
        if len(f) > 7 and f[1].upper() == want_local and f[2].upper() == want_remote:
            return int(f[7])
    return None


class WebSocketBridge:
    def __init__(self, shell_socket: Path, port: int = 47321) -> None:
        self.shell_socket = shell_socket
        self.port = port
        self.token = secrets.token_urlsafe(32)
        self._server: Any = None

    async def start(self) -> None:
        try:
            from websockets.asyncio.server import serve
        except ImportError:
            log.warning("WebSocket bridge needs the 'websockets' package (pip install 'nexus[kde]')")
            return
        for port in (self.port, 0):  # the usual port, or any free one if it's taken
            try:
                self._server = await serve(self._handle, "127.0.0.1", port, max_size=2**20,
                                           process_request=self._check_request)
                break
            except OSError as exc:
                log.debug("port %s unavailable: %s", port, exc)
        if self._server is None:
            log.warning("WebSocket bridge couldn't listen")
            return
        self.port = next(iter(self._server.sockets)).getsockname()[1]
        path = info_path()
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"port": self.port, "token": self.token}, f)
        log.info("WebSocket bridge on 127.0.0.1:%d (token in %s)", self.port, path)

    def _check_request(self, connection: Any, request: Any) -> Any:
        origin = request.headers.get("Origin", "")
        if origin.startswith(("http://", "https://")):
            log.warning("Refused a WebSocket connection from a web page (%s)", origin[:80])
            return connection.respond(403, "Forbidden\n")
        peer = connection.remote_address
        if peer and tcp_peer_uid(self.port, int(peer[1])) not in (None, os.getuid()):
            log.warning("Refused a WebSocket connection from another user")
            return connection.respond(403, "Forbidden\n")
        return None

    async def _handle(self, ws: Any) -> None:
        try:
            first = json.loads(await asyncio.wait_for(ws.recv(), TOKEN_TIMEOUT))
            given = str(first.get("token", "")) if isinstance(first, dict) else ""
        except Exception:
            given = ""
        if not hmac.compare_digest(given.encode(), self.token.encode()):
            await ws.close(4001, "bad token")
            return
        try:
            reader, writer = await asyncio.open_unix_connection(str(self.shell_socket))
        except OSError:
            await ws.close(1011, "NEXUS isn't running")
            return

        async def to_shell() -> None:
            async for msg in ws:
                if isinstance(msg, bytes):
                    msg = msg.decode(errors="replace")
                writer.write(msg.strip().replace("\n", " ").encode() + b"\n")
                await writer.drain()

        async def to_widget() -> None:
            while line := await reader.readline():
                await ws.send(line.decode(errors="replace").rstrip("\n"))

        tasks = [asyncio.create_task(to_shell()), asyncio.create_task(to_widget())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
            writer.close()
            try:
                await ws.close()
            except Exception:
                pass

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        info_path().unlink(missing_ok=True)
