"""KDE Plasma backend: the KWin counterpart of desktop/hyprland.py.

KWin has no "list windows" command, but it runs JavaScript: each query is a tiny KWin
script, loaded over D-Bus (org.kde.kwin.Scripting), that sends its answer back by calling
a D-Bus object this backend exports. A second, long-lived script reports window and
desktop events the same way.

Input (typing, shortcuts, clicks, moving the pointer) goes through ydotool, screenshots
through Spectacle, and Do Not Disturb through the standard notification inhibit call.
Everything here is local to the session bus; nothing is reachable from the network.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import tempfile
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from nexus.core import process
from nexus.desktop.base import DesktopError, Window

log = logging.getLogger("nexus.desktop.kwin")

_UUID = re.compile(r"^\{?[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\}?$")
BRIDGE_IFACE = "org.nexus.KWinBridge"
BRIDGE_PATH = "/kwinbridge"


class KWinError(DesktopError):
    pass


def _check_id(window_id: str) -> str:
    if not _UUID.match(window_id or ""):
        raise KWinError(f"invalid window id: {window_id!r}")
    return window_id


def _js(value: Any) -> str:
    """A Python value as a JavaScript literal (JSON is valid JS)."""
    return json.dumps(value)


# Helpers every script gets. Plain for-loops: KWin's JS engine is fine with them everywhere.
_PRELUDE = r"""
function __nxWin(w, stackIndex) {
    var g = w.frameGeometry;
    var names = [], ids = [];
    for (var i = 0; i < w.desktops.length; i++) { names.push(w.desktops[i].name); ids.push(w.desktops[i].x11DesktopNumber); }
    return {id: String(w.internalId), title: String(w.caption), cls: String(w.resourceClass || w.resourceName || ""),
            pid: w.pid, desktop: names.length ? names[0] : "", desktopNo: ids.length ? ids[0] : 0,
            all: w.onAllDesktops, x: Math.round(g.x), y: Math.round(g.y), w: Math.round(g.width), h: Math.round(g.height),
            minimized: w.minimized, fullscreen: w.fullScreen, above: w.keepAbove, skip: w.skipTaskbar,
            active: workspace.activeWindow === w, stack: stackIndex};
}
function __nxNormal(w) { return w.normalWindow && !w.deleted && w.managed !== false; }
function __nxFind(id) {
    var all = workspace.windowList();
    for (var i = 0; i < all.length; i++) { if (String(all[i].internalId) === id) return all[i]; }
    throw new Error("no window " + id);
}
function __nxDesktop(which) {
    var ds = workspace.desktops;
    for (var i = 0; i < ds.length; i++) {
        if (ds[i].x11DesktopNumber === which || ds[i].name === which || String(ds[i].x11DesktopNumber) === String(which)) return ds[i];
    }
    throw new Error("no desktop " + which);
}
"""

# Linux input key codes for ydotool (include/uapi/linux/input-event-codes.h).
_KEYCODES: dict[str, int] = {
    "ESC": 1, "ESCAPE": 1, "MINUS": 12, "EQUAL": 13, "BACKSPACE": 14, "TAB": 15, "RETURN": 28, "ENTER": 28,
    "KP_ENTER": 96, "SPACE": 57, "CAPSLOCK": 58, "DELETE": 111, "INSERT": 110, "HOME": 102, "END": 107,
    "PAGEUP": 104, "PRIOR": 104, "PAGEDOWN": 109, "NEXT": 109, "UP": 103, "DOWN": 108, "LEFT": 105, "RIGHT": 106,
    "PRINT": 99, "SEMICOLON": 39, "APOSTROPHE": 40, "GRAVE": 41, "BACKSLASH": 43, "COMMA": 51, "PERIOD": 52,
    "DOT": 52, "SLASH": 53, "BRACKETLEFT": 26, "BRACKETRIGHT": 27,
    **{c: code for c, code in zip("QWERTYUIOP", range(16, 26))},
    **{c: code for c, code in zip("ASDFGHJKL", range(30, 39))},
    **{c: code for c, code in zip("ZXCVBNM", range(44, 51))},
    **{str(n): 2 + (n - 1) % 10 for n in range(1, 11)}, "0": 11,
    **{f"F{n}": 58 + n for n in range(1, 11)}, "F11": 87, "F12": 88,
}
_MODCODES = {"CTRL": 29, "CONTROL": 29, "SHIFT": 42, "ALT": 56, "SUPER": 125, "META": 125}
_BUTTONS = {"left": "0xC0", "right": "0xC1", "middle": "0xC2"}


def keycode(key: str) -> int:
    k = key.upper()
    if k not in _KEYCODES:
        raise KWinError(f"unsupported key: {key!r}")
    return _KEYCODES[k]


def shortcut_sequence(mods: list[str], key: str) -> list[str]:
    """ydotool's "code:1 … code:0" for a chord: press mods, tap key, release mods."""
    codes = []
    for m in mods:
        if m.upper() not in _MODCODES:
            raise KWinError(f"unsupported modifier: {m!r}")
        codes.append(_MODCODES[m.upper()])
    k = keycode(key)
    return [f"{c}:1" for c in codes] + [f"{k}:1", f"{k}:0"] + [f"{c}:0" for c in reversed(codes)]


def window_from(d: dict[str, Any], focus_rank: int) -> Window:
    hidden = bool(d.get("minimized") and d.get("skip"))
    return Window(
        address=str(d.get("id", "")),
        title=str(d.get("title", "")),
        app_class=str(d.get("cls", "")),
        # windows NEXUS tucked away (minimised + off the taskbar) count as its hidden workspace
        workspace="special:nexus" if hidden else ("all" if d.get("all") else str(d.get("desktop") or "?")),
        workspace_id=int(d.get("desktopNo") or 0),
        pid=int(d.get("pid") or 0),
        floating=True,  # KWin windows float unless a tiling script is in use
        fullscreen=bool(d.get("fullscreen")),
        focus_history=focus_rank,
        at=(int(d.get("x", 0)), int(d.get("y", 0))),
        size=(int(d.get("w", 0)), int(d.get("h", 0))),
        pinned=bool(d.get("all")),
    )


class KWin:
    name = "KDE Plasma"

    def __init__(self) -> None:
        self._bus: Any = None
        self._bus_name = f"org.nexus.KWinBridge.p{os.getpid()}"
        self._pending: dict[str, asyncio.Future[str]] = {}
        self._event_cb: Callable[[str, str], Awaitable[None] | None] | None = None
        self._event_plugin: str | None = None
        self._lock = asyncio.Lock()
        self._inhibit: int | None = None
        self._dir = Path(tempfile.gettempdir())

    # ── connection ───────────────────────────────────────────────────────
    @property
    def available(self) -> bool:
        return bool(os.environ.get("DBUS_SESSION_BUS_ADDRESS") or os.environ.get("XDG_RUNTIME_DIR"))

    async def _connect(self) -> Any:
        if self._bus is not None:
            return self._bus
        try:
            from dbus_fast import BusType
            from dbus_fast.aio import MessageBus
            from dbus_fast.service import ServiceInterface, method
        except ImportError as exc:
            raise KWinError("the KDE backend needs dbus-fast (pip install 'nexus[kde]')") from exc

        backend = self

        class Bridge(ServiceInterface):
            def __init__(self) -> None:
                super().__init__(BRIDGE_IFACE)

            @method()
            def Result(self, token: "s", payload: "s") -> None:  # noqa: F821, N802
                fut = backend._pending.pop(token, None)
                if fut and not fut.done():
                    fut.set_result(payload)

            @method()
            def Event(self, name: "s", data: "s") -> None:  # noqa: F821, N802
                backend._dispatch_event(name, data)

        bus = await MessageBus(bus_type=BusType.SESSION).connect()
        bus.export(BRIDGE_PATH, Bridge())
        await bus.request_name(self._bus_name)
        self._bus = bus
        rt = os.environ.get("XDG_RUNTIME_DIR")
        if rt and Path(rt).is_dir():
            self._dir = Path(rt) / "nexus"
            self._dir.mkdir(mode=0o700, exist_ok=True)
        return bus

    async def _call(self, path: str, iface: str, member: str, signature: str = "", body: list[Any] | None = None,
                    destination: str = "org.kde.KWin") -> list[Any]:
        from dbus_fast import Message, MessageType

        bus = await self._connect()
        reply = await bus.call(Message(destination=destination, path=path, interface=iface, member=member,
                                       signature=signature, body=body or []))
        if reply.message_type == MessageType.ERROR:
            raise KWinError(f"{member}: {reply.error_name}: {reply.body[0] if reply.body else ''}")
        return reply.body

    async def _load(self, source: str, plugin: str) -> None:
        path = self._dir / f"{plugin}.js"
        path.write_text(source)
        os.chmod(path, 0o600)
        try:
            (script_id,) = await self._call("/Scripting", "org.kde.kwin.Scripting", "loadScript", "ss", [str(path), plugin])
            await self._call(f"/Scripting/Script{script_id}", "org.kde.kwin.Script", "run")
        finally:
            path.unlink(missing_ok=True)

    async def _unload(self, plugin: str) -> None:
        try:
            await self._call("/Scripting", "org.kde.kwin.Scripting", "unloadScript", "s", [plugin])
        except Exception:
            pass

    async def script(self, body: str, *, timeout: float = 3.0) -> Any:
        """Run `body` (a JS function body that may `return` a value) inside KWin."""
        async with self._lock:
            await self._connect()
            token = uuid.uuid4().hex
            plugin = f"nexus-{token[:12]}"
            fut: asyncio.Future[str] = asyncio.get_running_loop().create_future()
            self._pending[token] = fut
            source = (_PRELUDE + "var __nxOut;\ntry { __nxOut = {ok: true, value: (function() {\n" + body +
                      "\n})()}; } catch (e) { __nxOut = {ok: false, error: String(e)}; }\n"
                      f"callDBus({_js(self._bus_name)}, {_js(BRIDGE_PATH)}, {_js(BRIDGE_IFACE)}, \"Result\", "
                      f"{_js(token)}, JSON.stringify(__nxOut === undefined ? null : __nxOut));\n")
            try:
                await self._load(source, plugin)
                raw = await asyncio.wait_for(fut, timeout)
            except asyncio.TimeoutError as exc:
                raise KWinError("KWin didn't answer (is this a Plasma session?)") from exc
            finally:
                self._pending.pop(token, None)
                await self._unload(plugin)
        out = json.loads(raw) if raw else None
        if not out or not out.get("ok"):
            raise KWinError((out or {}).get("error", "KWin script failed"))
        return out.get("value")

    # ── queries ──────────────────────────────────────────────────────────
    async def windows(self) -> list[Window]:
        raw = await self.script("""
            var order = workspace.stackingOrder, out = [];
            for (var i = order.length - 1; i >= 0; i--) { if (__nxNormal(order[i])) out.push(__nxWin(order[i], i)); }
            return out;""")
        wins = []
        rank = 1
        for d in raw or []:  # top of the stack first; the active window is focus 0
            wins.append(window_from(d, 0 if d.get("active") else rank))
            rank += 0 if d.get("active") else 1
        return sorted(wins, key=lambda w: w.focus_history)

    async def active_window(self) -> Window | None:
        d = await self.script("var w = workspace.activeWindow; return w ? __nxWin(w, 0) : null;")
        return window_from(d, 0) if d else None

    async def workspaces(self) -> list[dict[str, Any]]:
        return await self.script("""
            var out = [], ds = workspace.desktops;
            for (var i = 0; i < ds.length; i++) out.push({id: ds[i].x11DesktopNumber, name: ds[i].name});
            return out;""") or []

    async def active_workspace(self) -> dict[str, Any]:
        return await self.script("var d = workspace.currentDesktop; return {id: d.x11DesktopNumber, name: d.name};") or {}

    async def monitors(self) -> list[dict[str, Any]]:
        return await self.script("""
            var out = [], ss = workspace.screens, act = workspace.activeScreen;
            for (var i = 0; i < ss.length; i++) {
                var g = ss[i].geometry;
                out.push({name: ss[i].name, x: g.x, y: g.y, width: g.width, height: g.height, focused: ss[i] === act});
            }
            return out;""") or []

    async def version(self) -> str:
        r = await process.run(["kwin_wayland", "--version"], timeout=5)
        return r.stdout.strip() or "KWin"

    # ── actions ──────────────────────────────────────────────────────────
    async def focus(self, address: str) -> None:
        await self.script(f"var w = __nxFind({_js(_check_id(address))}); w.minimized = false; workspace.activeWindow = w;")

    async def close(self, address: str) -> None:
        await self.script(f"__nxFind({_js(_check_id(address))}).closeWindow();")

    async def switch_workspace(self, workspace: int | str) -> None:
        await self.script(f"workspace.currentDesktop = __nxDesktop({_js(workspace)});")

    async def move_to_workspace(self, address: str, workspace: int | str, *, silent: bool = True) -> None:
        if str(workspace).startswith("special:"):  # Hyprland's hidden workspaces: hide instead
            return await self.hide(address)
        follow = "" if silent else "workspace.currentDesktop = d; workspace.activeWindow = w;"
        await self.script(f"var w = __nxFind({_js(_check_id(address))}), d = __nxDesktop({_js(workspace)}); w.desktops = [d]; {follow}")

    async def move_to_workspace_name(self, address: str, name: str) -> None:
        await self.move_to_workspace(address, name, silent=True)

    async def set_floating(self, address: str, floating: bool) -> None:
        _check_id(address)  # every KWin window already floats

    async def toggle_fullscreen(self, address: str) -> None:
        await self.script(f"var w = __nxFind({_js(_check_id(address))}); w.fullScreen = !w.fullScreen;")

    async def move_resize(self, address: str, x: int | None, y: int | None, w: int | None, h: int | None) -> None:
        parts = [f"{k}: {int(v)}" if v is not None else f"{k}: g.{k}" for k, v in (("x", x), ("y", y), ("width", w), ("height", h))]
        await self.script(f"var win = __nxFind({_js(_check_id(address))}), g = win.frameGeometry; win.frameGeometry = {{{', '.join(parts)}}};")

    async def pin(self, address: str) -> None:
        await self.script(f"__nxFind({_js(_check_id(address))}).onAllDesktops = true;")

    async def minimize(self, address: str) -> None:
        await self.script(f"__nxFind({_js(_check_id(address))}).minimized = true;")

    async def hide(self, address: str) -> None:
        """Out of sight: minimised and left off the taskbar, pager and Alt+Tab."""
        await self.script(f"var w = __nxFind({_js(_check_id(address))}); w.skipTaskbar = true; w.skipPager = true; "
                          "w.skipSwitcher = true; w.minimized = true;")

    async def reveal(self, address: str) -> None:
        """Bring a hidden window back into view (taskbar, Alt+Tab) and focus it."""
        await self.script(f"var w = __nxFind({_js(_check_id(address))}); w.skipTaskbar = false; w.skipPager = false; "
                          "w.skipSwitcher = false; w.minimized = false; workspace.activeWindow = w;")

    async def exec(self, command: str) -> None:
        """Run a desktop-entry Exec line (trusted .desktop entries only), detached."""
        import shlex

        argv = shlex.split(command)
        if not argv:
            raise KWinError("empty command")
        await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
                                             stderr=asyncio.subprocess.DEVNULL, start_new_session=True)

    # ── input (ydotool) ──────────────────────────────────────────────────
    def input_ready(self) -> tuple[bool, str]:
        if not shutil.which("ydotool"):
            return False, "ydotool is not installed (sudo pacman -S ydotool; the NEXUS-KDE installer sets it up)"
        return True, ""

    def pointer_ready(self) -> tuple[bool, str]:
        return self.input_ready()

    async def _ydotool(self, *args: str, timeout: float = 50) -> None:
        r = await process.run(["ydotool", *args], timeout=timeout)
        if not r.ok:
            hint = " (is ydotoold running? systemctl --user start ydotool)" if "socket" in r.stderr.lower() else ""
            raise KWinError(f"ydotool failed: {r.stderr.strip()[:160]}{hint}")

    async def type_text(self, text: str) -> None:
        await self._ydotool("type", "-d", "4", "--", text)

    async def send_shortcut(self, mods: list[str], key: str, address: str | None = None) -> None:
        if address:
            await self.focus(address)
            await asyncio.sleep(0.1)
        await self._ydotool("key", *shortcut_sequence(mods, key), timeout=5)

    async def move_cursor(self, x: int, y: int) -> None:
        await self._ydotool("mousemove", "--absolute", "-x", str(int(x)), "-y", str(int(y)), timeout=5)

    async def click(self, button: str = "left") -> None:
        if button not in _BUTTONS:
            raise KWinError(f"unsupported button: {button}")
        await self._ydotool("click", _BUTTONS[button], timeout=5)

    # ── screenshots (Spectacle) ──────────────────────────────────────────
    def capture_ready(self) -> tuple[bool, str]:
        return (shutil.which("spectacle") is not None, "spectacle is not installed (sudo pacman -S spectacle)")

    async def capture(self, path: Path, target: str = "screen") -> str:
        title = ""
        try:
            w = await self.active_window()
            title = w.title if w else ""
        except Exception:
            pass
        mode = "-a" if target == "active_window" else "-m"
        r = await process.run(["spectacle", "-b", "-n", mode, "-o", str(path)], timeout=15)
        if not r.ok or not path.exists() or path.stat().st_size == 0:
            raise KWinError(f"screen capture failed: {r.stderr.strip()[:200] or 'spectacle produced nothing'}")
        return title

    # ── Do Not Disturb (standard notification inhibit; Plasma honours it) ─
    async def do_not_disturb(self, on: bool) -> None:
        iface, path, dest = "org.freedesktop.Notifications", "/org/freedesktop/Notifications", "org.freedesktop.Notifications"
        try:
            if on and self._inhibit is None:
                (self._inhibit,) = await self._call(path, iface, "Inhibit", "ssa{sv}", ["nexus", "Do Not Disturb (NEXUS)", {}],
                                                    destination=dest)
            elif not on and self._inhibit is not None:
                await self._call(path, iface, "UnInhibit", "u", [self._inhibit], destination=dest)
                self._inhibit = None
        except Exception as exc:
            log.debug("Do Not Disturb failed: %s", exc)

    # ── events ───────────────────────────────────────────────────────────
    def _dispatch_event(self, name: str, data: str) -> None:
        cb = self._event_cb
        if cb is None:
            return
        try:
            result = cb(name, data)
            if asyncio.iscoroutine(result):
                asyncio.ensure_future(result)
        except Exception:
            log.debug("event handler failed", exc_info=True)

    def watch_events(self, callback: Callable[[str, str], Awaitable[None] | None]) -> None:
        """Hyprland-style events: activewindow "class,title", openwindow "id,desktop,class,title",
        closewindow "id", workspace "name"."""
        if self._event_cb is not None:
            return
        self._event_cb = callback
        asyncio.ensure_future(self._start_events())

    async def _start_events(self) -> None:
        try:
            await self._connect()
            self._event_plugin = f"nexus-events-{os.getpid()}"
            send = f"function __nxSend(n, d) {{ callDBus({_js(self._bus_name)}, {_js(BRIDGE_PATH)}, {_js(BRIDGE_IFACE)}, \"Event\", n, d); }}\n"
            source = send + r"""
workspace.windowActivated.connect(function (w) { if (w) __nxSend("activewindow", String(w.resourceClass) + "," + String(w.caption)); });
workspace.windowAdded.connect(function (w) {
    if (w && w.normalWindow) __nxSend("openwindow", String(w.internalId) + "," + (w.desktops.length ? w.desktops[0].name : "") + "," + String(w.resourceClass) + "," + String(w.caption));
});
workspace.windowRemoved.connect(function (w) { if (w) __nxSend("closewindow", String(w.internalId)); });
workspace.currentDesktopChanged.connect(function () { __nxSend("workspace", workspace.currentDesktop.name); });
"""
            await self._unload(self._event_plugin)
            await self._load(source, self._event_plugin)
        except Exception as exc:
            log.warning("KWin events unavailable: %s", exc)

    async def stop(self) -> None:
        if self._event_plugin:
            await self._unload(self._event_plugin)
            self._event_plugin = None
        if self._inhibit is not None:
            await self.do_not_disturb(False)
        if self._bus is not None:
            self._bus.disconnect()
            self._bus = None
