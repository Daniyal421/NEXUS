"""macOS desktop backend: windows, apps, keystrokes, screenshots.

Uses System Events through JavaScript for Automation (`osascript -l JavaScript`), so it needs the
Accessibility permission (and Automation → System Events), which the NEXUS app asks for on first run;
screenshots use `screencapture` and need Screen Recording. Spaces (virtual desktops) aren't scriptable
on macOS, so there is a single "workspace"; moving windows between Spaces isn't possible.

Window ids are "<pid>:<window index>" (stable until that app opens or closes a window).
"""
from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any, Awaitable, Callable

from nexus.desktop.base import DesktopError, Window
from nexus.platform import applescript_string

_JXA_HELPERS = r"""
const se = Application("System Events");
function procs() { return se.applicationProcesses.whose({backgroundOnly: false})(); }
function winOf(id) {
  const [pid, idx] = id.split(":").map(Number);
  const p = se.applicationProcesses.whose({unixId: pid})()[0];
  if (!p) throw new Error("no such window");
  const w = p.windows()[idx];
  if (!w) throw new Error("no such window");
  return [p, w];
}
"""

_KEYCODES = {"return": 36, "enter": 36, "tab": 48, "space": 49, "delete": 51, "backspace": 51, "escape": 53, "esc": 53,
             "left": 123, "right": 124, "down": 125, "up": 126, "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
             **{f"f{i}": c for i, c in enumerate((122, 120, 99, 118, 96, 97, 98, 100, 101, 109, 103, 111), start=1)}}
_MODS = {"super": "command down", "cmd": "command down", "command": "command down", "meta": "command down",
         "ctrl": "control down", "control": "control down", "alt": "option down", "option": "option down",
         "shift": "shift down"}


class MacDesktop:
    name = "macos"

    def __init__(self) -> None:
        self._callbacks: list[Callable[[str, str], Awaitable[None] | None]] = []

    @property
    def available(self) -> bool:
        return shutil.which("osascript") is not None

    async def _osa(self, script: str, *, js: bool = False, timeout: float = 8.0) -> str:
        argv = ["osascript", *(["-l", "JavaScript"] if js else []), "-e", script]
        proc = await asyncio.create_subprocess_exec(*argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout)
        except TimeoutError as exc:
            proc.kill()
            raise DesktopError("macOS didn't answer in time") from exc
        if proc.returncode != 0:
            msg = err.decode(errors="replace").strip()
            if "-1743" in msg or "not allowed" in msg.lower() or "assistive" in msg.lower():
                raise DesktopError("NEXUS needs Accessibility and Automation permission (System Settings → Privacy & Security)")
            raise DesktopError(msg.splitlines()[-1][:200] if msg else "osascript failed")
        return out.decode(errors="replace").strip()

    async def _jxa(self, body: str, timeout: float = 8.0) -> Any:
        out = await self._osa(_JXA_HELPERS + f"\n(function(){{ {body} }})();", js=True, timeout=timeout)
        return json.loads(out) if out else None

    # ── queries ──────────────────────────────────────────────────────────
    async def windows(self) -> list[Window]:
        raw = await self._jxa("""
            const out = [];
            for (const p of procs()) {
              let ws; try { ws = p.windows(); } catch (e) { continue; }
              const front = p.frontmost();
              ws.forEach((w, i) => {
                let pos = [0, 0], size = [0, 0], title = "";
                try { pos = w.position(); size = w.size(); title = w.name() || ""; } catch (e) {}
                out.push({id: p.unixId() + ":" + i, title: title, app: p.name(), pid: p.unixId(),
                          focused: front && i === 0, x: pos[0], y: pos[1], w: size[0], h: size[1]});
              });
            }
            return JSON.stringify(out);""") or []
        wins, rank = [], 1
        for d in raw:
            focus = 0 if d.get("focused") else rank
            rank += 0 if d.get("focused") else 1
            wins.append(Window(address=d["id"], title=d.get("title", ""), app_class=d.get("app", ""), workspace="1",
                               workspace_id=1, pid=int(d.get("pid", 0)), floating=False, fullscreen=False,
                               focus_history=focus, at=(int(d.get("x", 0)), int(d.get("y", 0))),
                               size=(int(d.get("w", 0)), int(d.get("h", 0)))))
        return sorted(wins, key=lambda w: w.focus_history)

    async def active_window(self) -> Window | None:
        wins = await self.windows()
        return next((w for w in wins if w.focus_history == 0), None)

    async def workspaces(self) -> list[dict[str, Any]]:
        return [{"id": 1, "name": "Desktop"}]

    async def active_workspace(self) -> dict[str, Any]:
        return {"id": 1, "name": "Desktop"}

    async def monitors(self) -> list[dict[str, Any]]:
        raw = await self._osa('ObjC.import("AppKit"); JSON.stringify($.NSScreen.screens.js.map((s, i) => '
                              '({name: "Display " + (i + 1), x: s.frame.origin.x, y: s.frame.origin.y, '
                              'width: s.frame.size.width, height: s.frame.size.height, focused: i === 0})))', js=True)
        return json.loads(raw) if raw else []

    async def version(self) -> str:
        proc = await asyncio.create_subprocess_exec("sw_vers", "-productVersion", stdout=asyncio.subprocess.PIPE)
        out, _ = await proc.communicate()
        return f"macOS {out.decode().strip()}"

    # ── actions ──────────────────────────────────────────────────────────
    async def focus(self, address: str) -> None:
        await self._jxa(f'const [p, w] = winOf({json.dumps(address)}); p.frontmost = true; '
                        f'try {{ w.actions.byName("AXRaise").perform(); }} catch (e) {{}} return "null";')

    async def close(self, address: str) -> None:
        await self._jxa(f'const [p, w] = winOf({json.dumps(address)}); '
                        f'const b = w.buttons.whose({{subrole: "AXCloseButton"}})(); if (b.length) b[0].click(); return "null";')

    async def minimize(self, address: str) -> None:
        await self._jxa(f'const [p, w] = winOf({json.dumps(address)}); w.attributes.byName("AXMinimized").value = true; return "null";')

    async def hide(self, address: str) -> None:
        await self._jxa(f'const [p, w] = winOf({json.dumps(address)}); p.visible = false; return "null";')

    async def reveal(self, address: str) -> None:
        await self._jxa(f'const [p, w] = winOf({json.dumps(address)}); p.visible = true; p.frontmost = true; return "null";')

    async def toggle_fullscreen(self, address: str) -> None:
        await self._jxa(f'const [p, w] = winOf({json.dumps(address)}); const a = w.attributes.byName("AXFullScreen"); '
                        f'a.value = !a.value(); return "null";')

    async def move_resize(self, address: str, x: int | None, y: int | None, w: int | None, h: int | None) -> None:
        parts = []
        if x is not None and y is not None:
            parts.append(f"w.position = [{int(x)}, {int(y)}];")
        if w is not None and h is not None:
            parts.append(f"w.size = [{int(w)}, {int(h)}];")
        await self._jxa(f'const [p, w] = winOf({json.dumps(address)}); {" ".join(parts)} return "null";')

    async def set_floating(self, address: str, floating: bool) -> None:
        return None  # every macOS window floats

    async def pin(self, address: str) -> None:
        raise DesktopError("macOS can't pin a window to every Space from a script")

    async def switch_workspace(self, workspace: int | str) -> None:
        raise DesktopError("macOS Spaces can't be switched from a script; use Ctrl+←/→")

    async def move_to_workspace(self, address: str, workspace: int | str, *, silent: bool = True) -> None:
        raise DesktopError("macOS Spaces can't be changed from a script")

    async def move_to_workspace_name(self, address: str, name: str) -> None:
        raise DesktopError("macOS Spaces can't be changed from a script")

    async def exec(self, command: str) -> None:
        import shlex

        from nexus.core import process

        process.spawn_detached(shlex.split(command))

    # ── input ────────────────────────────────────────────────────────────
    def input_ready(self) -> tuple[bool, str]:
        return (self.available, "osascript not found")

    def pointer_ready(self) -> tuple[bool, str]:
        return (shutil.which("cliclick") is not None, "clicking needs cliclick (brew install cliclick)")

    async def type_text(self, text: str) -> None:
        await self._osa(f'tell application "System Events" to keystroke {applescript_string(text[:2000])}', timeout=60)

    async def send_shortcut(self, mods: list[str], key: str, address: str | None = None) -> None:
        if address:
            await self.focus(address)
        using = ", ".join(_MODS[m.casefold()] for m in mods if m.casefold() in _MODS)
        using = f" using {{{using}}}" if using else ""
        k = key.casefold()
        if k in _KEYCODES:
            await self._osa(f'tell application "System Events" to key code {_KEYCODES[k]}{using}')
        elif len(key) == 1:
            await self._osa(f'tell application "System Events" to keystroke {applescript_string(key.lower())}{using}')
        else:
            raise DesktopError(f"unknown key {key!r}")

    async def move_cursor(self, x: int, y: int) -> None:
        await self._cliclick(f"m:{int(x)},{int(y)}")

    async def click(self, button: str = "left") -> None:
        await self._cliclick({"left": "c:.", "right": "rc:.", "middle": "c:."}.get(button, "c:."))

    async def _cliclick(self, arg: str) -> None:
        ok, why = self.pointer_ready()
        if not ok:
            raise DesktopError(why)
        proc = await asyncio.create_subprocess_exec("cliclick", arg)
        await proc.wait()

    # ── screen ───────────────────────────────────────────────────────────
    def capture_ready(self) -> tuple[bool, str]:
        return (shutil.which("screencapture") is not None, "screencapture not found")

    async def capture(self, path: Path, target: str = "screen") -> str:
        args = ["screencapture", "-x"]
        if target == "area":
            args.append("-i")  # the user drags a rectangle
        elif target == "active_window":
            win = await self.active_window()
            if win and win.size[0] > 0:
                args += ["-R", f"{win.at[0]},{win.at[1]},{win.size[0]},{win.size[1]}"]
        proc = await asyncio.create_subprocess_exec(*args, str(path), stderr=asyncio.subprocess.PIPE)
        _, err = await asyncio.wait_for(proc.communicate(), 120 if target == "area" else 15)
        if proc.returncode != 0 or not path.exists():
            raise DesktopError("screenshot failed — allow Screen Recording for NEXUS in System Settings → Privacy & Security"
                               if not err else err.decode(errors="replace").strip()[:200])
        return target

    async def do_not_disturb(self, on: bool) -> None:
        # Focus modes have no public API; a Shortcuts shortcut named "NEXUS Focus On/Off" is used if you make one.
        name = "NEXUS Focus On" if on else "NEXUS Focus Off"
        if not shutil.which("shortcuts"):
            raise DesktopError("Do Not Disturb needs the Shortcuts app")
        proc = await asyncio.create_subprocess_exec("shortcuts", "run", name, stderr=asyncio.subprocess.PIPE)
        _, err = await proc.communicate()
        if proc.returncode != 0:
            raise DesktopError(f"make a Shortcut called “{name}” that turns Do Not Disturb {'on' if on else 'off'}")

    def watch_events(self, callback: Callable[[str, str], Awaitable[None] | None]) -> None:
        self._callbacks.append(callback)  # no window event stream on macOS; the app polls instead
