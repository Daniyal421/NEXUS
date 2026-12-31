"""Local control socket ($XDG_RUNTIME_DIR/nexus/control.sock).

Unix socket only — never TCP — in a 0700 directory, socket mode 0600, and each
peer's uid is checked with SO_PEERCRED. One JSON request per connection:
  {"command": "toggle"}  show | hide | toggle | expand | compact | activate | cancel | status | submit |
                         explain | peek
It lets Hyprland keybindings drive a running NEXUS (`nexus --activate`).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
import struct
from pathlib import Path
from typing import TYPE_CHECKING, Any

from nexus.core.events import Event
from nexus.core.paths import runtime_dir

if TYPE_CHECKING:
    from nexus.app.runtime import NexusRuntime

log = logging.getLogger("nexus.control")

COMMANDS = {"show", "hide", "toggle", "expand", "compact", "activate", "cancel", "status", "submit", "explain", "peek"}


def socket_path() -> Path:
    return runtime_dir() / "control.sock"


def _peer_uid(writer: asyncio.StreamWriter) -> int | None:
    sock = writer.get_extra_info("socket")
    if sock is None:
        return None
    if hasattr(socket, "SO_PEERCRED"):  # Linux: struct ucred {pid, uid, gid}
        creds = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        _pid, uid, _gid = struct.unpack("3i", creds)
        return uid
    if hasattr(socket, "LOCAL_PEERCRED"):  # macOS/BSD: struct xucred {version, uid, ngroups, groups[16]}
        creds = sock.getsockopt(0, socket.LOCAL_PEERCRED, 76)  # level SOL_LOCAL = 0
        _version, uid = struct.unpack_from("Ii", creds)
        return uid
    return None


class ControlServer:
    def __init__(self, runtime: "NexusRuntime") -> None:
        self.rt = runtime
        self._server: asyncio.base_events.Server | None = None

    async def start(self) -> None:
        path = socket_path()
        if path.exists():
            path.unlink()
        self._server = await asyncio.start_unix_server(self._handle, path=str(path))
        os.chmod(path, 0o600)
        log.info("Control socket at %s", path)

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            if _peer_uid(writer) != os.getuid():
                await self._reply(writer, {"ok": False, "error": "permission denied"})
                return
            line = await asyncio.wait_for(reader.readline(), 5)
            req = json.loads(line or b"{}")
            await self._reply(writer, await self.dispatch(str(req.get("command", "")), req))
        except Exception as exc:
            await self._reply(writer, {"ok": False, "error": str(exc)[:200]})
        finally:
            writer.close()

    async def _reply(self, writer: asyncio.StreamWriter, data: dict[str, Any]) -> None:
        writer.write(json.dumps(data).encode() + b"\n")
        await writer.drain()

    async def dispatch(self, command: str, req: dict[str, Any]) -> dict[str, Any]:
        if command not in COMMANDS:
            return {"ok": False, "error": f"unknown command; use one of {sorted(COMMANDS)}"}
        rt, s = self.rt, self.rt.services
        if command == "status":
            return {"ok": True, "state": s.state.state.value, "voice": rt.voice is not None, "model": s.models.active}
        if command == "cancel":
            if rt.voice:
                await rt.voice.stand_by("cancelled via control socket")
            else:
                await rt.orchestrator.cancel("cancelled via control socket")
            return {"ok": True}
        if command == "activate":
            if rt.voice is None and not await rt.start_voice():
                return {"ok": False, "error": "voice unavailable"}
            # The old window pops up; the shell shows listening in its capsule instead.
            cmd = "show" if s.config.ui.frontend == "window" else "listen"
            await s.bus.publish(Event("control.command", {"command": cmd}, source="control"))
            await rt.voice.activate()
            return {"ok": True}
        if command == "explain":  # explain the highlighted text (KDE shortcut; Hyprland uses the shell)
            from nexus.security.secrets import contains_secret
            from nexus.ui.selection import build_request, read_selection

            text = await read_selection()
            if not text:
                return {"ok": False, "error": "nothing is highlighted"}
            if contains_secret(text):
                return {"ok": False, "error": "that looks like a password or key, so it isn't sent to the model"}
            await s.bus.publish(Event("control.command", {"command": "show"}, source="control"))
            asyncio.create_task(rt.orchestrator.submit(build_request(text), modality="text"))
            return {"ok": True}
        if command == "peek":  # show / hide NEXUS's hidden browser window
            if s.desktop is None or not s.desktop.available or s.browser is None:
                return {"ok": False, "error": "no browser window to show"}
            for w in await s.desktop.windows():
                if s.browser._is_ours(w.app_class):
                    if w.workspace == "special:nexus" or "special" in w.workspace:
                        await s.desktop.reveal(w.address)
                    else:
                        await s.desktop.move_to_workspace_name(w.address, "special:nexus")
                    return {"ok": True}
            return {"ok": False, "error": "NEXUS's browser isn't open"}
        if command == "submit":
            text = str(req.get("text", "")).strip()[:4000]
            if not text:
                return {"ok": False, "error": "text required"}
            asyncio.create_task(rt.orchestrator.submit(text, modality="text"))
            return {"ok": True}
        payload = {"command": command}
        if command == "expand" and req.get("page"):
            payload["page"] = str(req["page"])[:20]
        await s.bus.publish(Event("control.command", payload, source="control"))
        return {"ok": True}

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            await self._server.wait_closed()
        try:
            socket_path().unlink()
        except FileNotFoundError:
            pass


def send(command: str, **extra: Any) -> dict[str, Any]:
    """Client side, used by `nexus --toggle` etc."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(5)
        sock.connect(str(socket_path()))
        sock.sendall(json.dumps({"command": command, **extra}).encode() + b"\n")
        data = b""
        while not data.endswith(b"\n"):
            chunk = sock.recv(4096)
            if not chunk:
                break
            data += chunk
    return json.loads(data or b"{}")
