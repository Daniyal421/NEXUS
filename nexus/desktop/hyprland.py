"""Hyprland adapter: the only module that talks to the compositor.

Uses the IPC sockets directly ($XDG_RUNTIME_DIR/hypr/<signature>/.socket.sock
for requests, .socket2.sock for the event stream) rather than shelling out.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from nexus.core import process
from nexus.desktop.base import DesktopError, Window

log = logging.getLogger("nexus.desktop.hyprland")

_ADDRESS = re.compile(r"^0x[0-9a-fA-F]+$")
_SAFE_SHORTCUT_KEY = re.compile(r"^[A-Za-z0-9_]+$")


class HyprlandError(DesktopError):
    pass


def socket_dir() -> Path | None:
    signature = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    if not signature or "/" in signature:
        return None
    base = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "hypr" / signature
    return base if base.is_dir() else None


def _check_address(address: str) -> str:
    if not _ADDRESS.match(address):
        raise HyprlandError(f"invalid window address {address!r}")
    return address


_WORKSPACE = re.compile(r"-?\d{1,3}|name:[\w-]{1,32}|special(:[\w-]{1,32})?|[+-]\d{1,2}|e[+-]\d{1,2}")


def _check_workspace(ws: str) -> str:
    if not _WORKSPACE.fullmatch(ws):
        raise HyprlandError(f"invalid workspace {ws!r}")
    return ws


def _lua_ws(ws: str) -> str:
    return ws if re.fullmatch(r"-?\d{1,3}", ws) else _lua_str(ws)


def _lua_str(text: str) -> str:
    """A Lua string literal that cannot break out of its quotes."""
    out = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r").replace("\x00", "")
    return f'"{out}"'


class Hyprland:
    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory or socket_dir()
        self._event_task: asyncio.Task[None] | None = None
        self._lua: bool | None = None

    @property
    def available(self) -> bool:
        return self.directory is not None and (self.directory / ".socket.sock").exists()

    async def request(self, command: str, *, timeout: float = 3.0) -> str:
        if not self.available:
            raise HyprlandError("Hyprland IPC socket not available")
        assert self.directory
        if "\n" in command or "\x00" in command:
            raise HyprlandError("invalid command")
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_unix_connection(str(self.directory / ".socket.sock")), timeout
            )
            writer.write(command.encode())
            await writer.drain()
            data = await asyncio.wait_for(reader.read(-1), timeout)
            writer.close()
        except (OSError, TimeoutError) as exc:
            raise HyprlandError(f"IPC failed: {exc}") from exc
        return data.decode(errors="replace")

    async def query(self, what: str) -> Any:
        raw = await self.request(f"j/{what}")
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise HyprlandError(f"unexpected reply to {what}: {raw[:200]}") from exc

    async def dispatch(self, dispatcher: str, arg: str = "") -> None:
        """Legacy text dispatcher (Hyprland < 0.55)."""
        reply = (await self.request(f"dispatch {dispatcher} {arg}".strip())).strip()
        if reply != "ok":
            raise HyprlandError(f"{dispatcher} failed: {reply or 'no reply'}")

    async def act(self, legacy: tuple[str, str], lua: str) -> None:
        """Run an action in whichever dispatcher dialect this Hyprland speaks.

        Hyprland 0.55+ replaced text dispatchers with a Lua API
        (``hl.dsp.window.float({...})``). The dialect is detected from the
        first reply and remembered. Note: Hyprland answers "ok" even when a
        window address matches nothing, so callers verify outcomes.
        """
        if self._lua is not True:
            reply = (await self.request(f"dispatch {legacy[0]} {legacy[1]}".strip())).strip()
            if reply == "ok":
                self._lua = False
                return
            if "hl.dispatch(" not in reply:
                raise HyprlandError(f"{legacy[0]} failed: {reply or 'no reply'}")
            self._lua = True
            log.info("Hyprland uses the Lua dispatcher API")
        reply = (await self.request(f"dispatch {lua}")).strip()
        if reply != "ok":
            raise HyprlandError(f"{lua.split('(')[0]} failed: {reply.split(']:')[-1].strip() or 'no reply'}")

    # ── queries ──────────────────────────────────────────────────────────
    async def windows(self) -> list[Window]:
        clients = await self.query("clients")
        wins = [Window.from_client(c) for c in clients if c.get("mapped", True) and c.get("address")]
        return sorted(wins, key=lambda w: w.focus_history)

    async def active_window(self) -> Window | None:
        data = await self.query("activewindow")
        return Window.from_client(data) if isinstance(data, dict) and data.get("address") else None

    async def workspaces(self) -> list[dict[str, Any]]:
        return await self.query("workspaces")

    async def active_workspace(self) -> dict[str, Any]:
        return await self.query("activeworkspace")

    async def monitors(self) -> list[dict[str, Any]]:
        return await self.query("monitors")

    async def version(self) -> str:
        return (await self.query("version")).get("tag", "unknown")

    # ── actions ──────────────────────────────────────────────────────────
    async def focus(self, address: str) -> None:
        a = _check_address(address)
        await self.act(("focuswindow", f"address:{a}"), f'hl.dsp.focus({{ window = "address:{a}" }})')

    async def close(self, address: str) -> None:
        a = _check_address(address)
        await self.act(("closewindow", f"address:{a}"), f'hl.dsp.window.close({{ window = "address:{a}" }})')

    async def switch_workspace(self, workspace: int | str) -> None:
        ws = _check_workspace(str(workspace))
        await self.act(("workspace", ws), f"hl.dsp.focus({{ workspace = {_lua_ws(ws)} }})")

    async def move_to_workspace(self, address: str, workspace: int | str, *, silent: bool = True) -> None:
        a, ws = _check_address(address), _check_workspace(str(workspace))
        cmd = "movetoworkspacesilent" if silent else "movetoworkspace"
        follow = "false" if silent else "true"
        await self.act((cmd, f"{ws},address:{a}"), f'hl.dsp.window.move({{ workspace = {_lua_ws(ws)}, follow = {follow}, window = "address:{a}" }})')

    async def set_floating(self, address: str, floating: bool) -> None:
        a = _check_address(address)
        action = "enable" if floating else "disable"
        await self.act(("setfloating" if floating else "settiled", f"address:{a}"), f'hl.dsp.window.float({{ action = "{action}", window = "address:{a}" }})')

    async def toggle_fullscreen(self, address: str) -> None:
        a = _check_address(address)
        await self.focus(a)  # also settles which dialect is in use
        if self._lua:
            await self.act(("fullscreen", "0"), f'hl.dsp.window.fullscreen({{ window = "address:{a}" }})')
        else:
            await self.dispatch("fullscreen", "0")

    async def move_resize(self, address: str, x: int | None, y: int | None, w: int | None, h: int | None) -> None:
        a = _check_address(address)
        if w is not None and h is not None:
            await self.act(("resizewindowpixel", f"exact {int(w)} {int(h)},address:{a}"), f'hl.dsp.window.resize({{ x = {int(w)}, y = {int(h)}, window = "address:{a}" }})')
        if x is not None and y is not None:
            await self.act(("movewindowpixel", f"exact {int(x)} {int(y)},address:{a}"), f'hl.dsp.window.move({{ x = {int(x)}, y = {int(y)}, window = "address:{a}" }})')

    async def pin(self, address: str) -> None:
        a = _check_address(address)
        await self.act(("pin", f"address:{a}"), f'hl.dsp.window.pin({{ window = "address:{a}" }})')

    async def minimize(self, address: str) -> None:
        """Hyprland has no minimise; move the window to a special workspace."""
        await self.move_to_workspace(address, "special:minimized", silent=True)

    async def reveal(self, address: str) -> None:
        """Bring a window from a hidden (special) workspace to the current one and focus it."""
        ws = await self.active_workspace()
        await self.move_to_workspace(address, ws.get("id", 1), silent=False)

    async def move_to_workspace_name(self, address: str, name: str) -> None:
        await self.move_to_workspace(address, name, silent=True)

    async def send_shortcut(self, mods: list[str], key: str, address: str | None = None) -> None:
        allowed = {"SUPER", "SHIFT", "CTRL", "CONTROL", "ALT", "MOD2", "MOD3", "MOD5"}
        mods_u = [m.upper() for m in mods]
        if any(m not in allowed for m in mods_u) or not _SAFE_SHORTCUT_KEY.match(key):
            raise HyprlandError("invalid shortcut")
        target = f",address:{_check_address(address)}" if address else ","
        window = f', window = "address:{address}"' if address else ""
        await self.act(("sendshortcut", f"{' '.join(mods_u)},{key}{target}"), f'hl.dsp.send_shortcut({{ mods = "{" ".join(mods_u)}", key = "{key}"{window} }})')

    async def move_cursor(self, x: int, y: int) -> None:
        await self.act(("movecursor", f"{int(x)} {int(y)}"), f"hl.dsp.cursor.move({{ x = {int(x)}, y = {int(y)} }})")

    async def exec(self, command: str) -> None:
        """Run a desktop-entry Exec line through Hyprland (used only for trusted .desktop entries)."""
        await self.act(("exec", command), f"hl.dsp.exec_cmd({_lua_str(command)})")

    # ── input, screenshots, notifications (same methods on every backend) ─
    name = "Hyprland"

    def input_ready(self) -> tuple[bool, str]:
        return (shutil.which("wtype") is not None, "wtype is not installed (sudo pacman -S wtype)")

    async def type_text(self, text: str) -> None:
        r = await process.run(["wtype", "-d", "4", "--", text], timeout=50)
        if not r.ok:
            raise HyprlandError(r.stderr.strip()[:200] or "wtype failed")

    def pointer_ready(self) -> tuple[bool, str]:
        if not self.available:
            return False, "Hyprland is not running"
        return (shutil.which("wlrctl") is not None, "wlrctl is not installed (yay -S wlrctl)")

    async def click(self, button: str = "left") -> None:
        r = await process.run(["wlrctl", "pointer", "click", button], timeout=5)
        if not r.ok:
            raise HyprlandError(f"wlrctl failed: {r.stderr.strip()[:200]}")

    def capture_ready(self) -> tuple[bool, str]:
        return (shutil.which("grim") is not None, "grim is not installed")

    async def capture(self, path: Path, target: str = "screen") -> str:
        """Screenshot to `path`; returns the focused window's title."""
        argv, title = ["grim"], ""
        if target == "area":
            if not shutil.which("slurp"):
                raise HyprlandError("selecting an area needs slurp (sudo pacman -S slurp)")
            sel = await process.run(["slurp", "-d"], timeout=120)
            if not sel.ok or not sel.stdout.strip():
                raise HyprlandError("area selection cancelled")
            argv += ["-g", sel.stdout.strip()]
            w = await self.active_window() if self.available else None
            title = w.title if w else ""
        elif target == "active_window" and self.available:
            w = await self.active_window()
            if w:
                title = w.title
                argv += ["-g", f"{w.at[0]},{w.at[1]} {w.size[0]}x{w.size[1]}"]
        elif self.available:
            try:  # only the focused monitor
                mon = next((m for m in await self.monitors() if m.get("focused")), None)
                if mon:
                    argv += ["-o", mon["name"]]
                w = await self.active_window()
                title = w.title if w else ""
            except Exception:
                pass
        r = await process.run([*argv, str(path)], timeout=10)
        if not r.ok:
            raise HyprlandError(f"screen capture failed: {r.stderr.strip()[:200]}")
        return title

    async def do_not_disturb(self, on: bool) -> None:
        """Silence notification pop-ups (swaync)."""
        if shutil.which("swaync-client"):
            await process.run(["swaync-client", "-dn" if on else "-df"], timeout=5)

    # ── event stream ─────────────────────────────────────────────────────
    def watch_events(self, callback: Callable[[str, str], Awaitable[None] | None]) -> None:
        if not self.available or self._event_task:
            return
        self._event_task = asyncio.create_task(self._event_loop(callback), name="hyprland-events")

    async def _event_loop(self, callback: Callable[[str, str], Awaitable[None] | None]) -> None:
        assert self.directory
        delay = 1.0
        while True:
            try:
                reader, writer = await asyncio.open_unix_connection(str(self.directory / ".socket2.sock"))
                delay = 1.0
                while line := await reader.readline():
                    name, _, data = line.decode(errors="replace").rstrip("\n").partition(">>")
                    result = callback(name, data)
                    if asyncio.iscoroutine(result):
                        await result
                writer.close()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.debug("Hyprland event stream error: %s", exc)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30.0)  # bounded backoff, never a hot loop

    async def stop(self) -> None:
        if self._event_task:
            self._event_task.cancel()
            try:
                await self._event_task
            except asyncio.CancelledError:
                pass
            self._event_task = None
