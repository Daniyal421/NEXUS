"""Desktop tools: applications, windows, workspaces, input (via the Hyprland adapter)."""

from __future__ import annotations

import asyncio
import shutil
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field

from nexus.core import process
from nexus.desktop.hyprland import HyprlandError, Window
from nexus.security.policy import Assessment, RiskLevel
from nexus.tools.base import Tool, ToolArgs, ToolContext, ToolResult


def _hypr(services) -> tuple[bool, str]:
    return (services.hyprland is not None and services.hyprland.available, "Hyprland is not running")


async def match_window(services, query: str) -> tuple[Window | None, list[Window]]:
    """Resolve a window from an address, class or title fragment."""
    windows = await services.hyprland.windows()
    q = query.strip().casefold()
    exact = [w for w in windows if w.address.casefold() == q]
    if exact:
        return exact[0], exact
    scored = []
    for w in windows:
        cls, title = w.app_class.casefold(), w.title.casefold()
        if q == cls or q == title:
            scored.append((3, w))
        elif q in cls:
            scored.append((2, w))
        elif q in title:
            scored.append((1, w))
    if not scored:
        return None, []
    top = max(s for s, _ in scored)
    best = [w for s, w in scored if s == top]
    best.sort(key=lambda w: w.focus_history)  # most recently focused first
    return (best[0] if len(best) == 1 or top >= 2 else None), best


class WindowQuery(ToolArgs):
    window: str = Field(description="Window address (0x…), application class (e.g. 'firefox') or part of its title")


class ListWindows(Tool):
    name = "list_windows"
    description = "List open windows with title, application class, workspace and which one is focused."
    category = "desktop"

    def available(self, s):
        return _hypr(s)

    async def run(self, args, ctx):
        windows = await ctx.services.hyprland.windows()
        data = [w.to_dict() for w in windows]
        return ToolResult.success(f"{len(data)} open windows", data)


class ActiveWindow(Tool):
    name = "get_active_window"
    description = "Return the currently focused window."
    category = "desktop"

    def available(self, s):
        return _hypr(s)

    async def run(self, args, ctx):
        w = await ctx.services.hyprland.active_window()
        return ToolResult.success("no focused window" if w is None else f"focused: {w.title}", w.to_dict() if w else None)


class ListWorkspaces(Tool):
    name = "list_workspaces"
    description = "List workspaces with their window counts and the active one."
    category = "desktop"

    def available(self, s):
        return _hypr(s)

    async def run(self, args, ctx):
        h = ctx.services.hyprland
        spaces, active = await asyncio.gather(h.workspaces(), h.active_workspace())
        data = [
            {"id": w.get("id"), "name": w.get("name"), "windows": w.get("windows"), "last_window": w.get("lastwindowtitle"), "active": w.get("id") == active.get("id")}
            for w in sorted(spaces, key=lambda w: w.get("id", 0))
        ]
        return ToolResult.success(f"{len(data)} workspaces; active {active.get('name')}", data)


class FocusWindow(Tool):
    name = "focus_window"
    description = "Focus (bring to front) an open window."
    category = "desktop"
    Args = WindowQuery
    risk = RiskLevel.REVERSIBLE

    def available(self, s):
        return _hypr(s)

    async def run(self, args, ctx):
        win, candidates = await match_window(ctx.services, args.window)
        if win is None:
            if candidates:
                return ToolResult.failure("Several windows match; be specific.", [w.to_dict() for w in candidates])
            return ToolResult.failure(f"No open window matches {args.window!r}.")
        h = ctx.services.hyprland
        await h.focus(win.address)
        for _ in range(10):
            active = await h.active_window()
            if active and active.address == win.address:
                return ToolResult.success(f"Focused {win.title} ({win.app_class})")
            await asyncio.sleep(0.05)
        return ToolResult.failure(f"Asked Hyprland to focus {win.title}, but it is not the active window.")


class CloseWindow(Tool):
    name = "close_window"
    description = "Close an open window (the application may lose unsaved work)."
    category = "desktop"
    Args = WindowQuery
    risk = RiskLevel.SENSITIVE

    def available(self, s):
        return _hypr(s)

    async def run(self, args, ctx):
        win, candidates = await match_window(ctx.services, args.window)
        if win is None:
            if candidates:
                return ToolResult.failure("Several windows match; be specific.", [w.to_dict() for w in candidates])
            return ToolResult.failure(f"No open window matches {args.window!r}.")
        await ctx.services.hyprland.close(win.address)
        for _ in range(10):  # verify instead of assuming
            await asyncio.sleep(0.2)
            if not any(w.address == win.address for w in await ctx.services.hyprland.windows()):
                return ToolResult.success(f"Closed {win.title}")
        return ToolResult.failure(f"Asked {win.app_class} to close, but the window is still open (it may be asking to save).")


class SwitchWorkspaceArgs(ToolArgs):
    workspace: int = Field(ge=1, le=99, description="Workspace number")


class SwitchWorkspace(Tool):
    name = "switch_workspace"
    description = "Switch to a workspace by number."
    category = "desktop"
    Args = SwitchWorkspaceArgs
    risk = RiskLevel.REVERSIBLE

    def available(self, s):
        return _hypr(s)

    async def run(self, args, ctx):
        await ctx.services.hyprland.switch_workspace(args.workspace)
        return ToolResult.success(f"Switched to workspace {args.workspace}")


class MoveWindowArgs(ToolArgs):
    window: str = Field(description="Window address, class or title fragment")
    workspace: int = Field(ge=1, le=99)


class MoveWindowToWorkspace(Tool):
    name = "move_window_to_workspace"
    description = "Move a window to another workspace without following it."
    category = "desktop"
    Args = MoveWindowArgs
    risk = RiskLevel.REVERSIBLE

    def available(self, s):
        return _hypr(s)

    async def run(self, args, ctx):
        win, candidates = await match_window(ctx.services, args.window)
        if win is None:
            return ToolResult.failure("No unique window matches.", [w.to_dict() for w in candidates])
        await ctx.services.hyprland.move_to_workspace(win.address, args.workspace)
        return ToolResult.success(f"Moved {win.title} to workspace {args.workspace}")


class WindowLayoutArgs(ToolArgs):
    window: str
    action: Literal["float", "tile", "fullscreen", "pin", "minimize", "move", "resize"]
    x: int | None = Field(None, description="For move: pixels from the left")
    y: int | None = Field(None, description="For move: pixels from the top")
    width: int | None = Field(None, ge=50, le=10000)
    height: int | None = Field(None, ge=50, le=10000)


class ArrangeWindow(Tool):
    name = "arrange_window"
    description = "Change a window's layout: float, tile, fullscreen toggle, pin, minimize, move (x,y) or resize (width,height)."
    category = "desktop"
    Args = WindowLayoutArgs
    risk = RiskLevel.REVERSIBLE

    def available(self, s):
        return _hypr(s)

    async def run(self, args, ctx):
        h = ctx.services.hyprland
        win, candidates = await match_window(ctx.services, args.window)
        if win is None:
            return ToolResult.failure("No unique window matches.", [w.to_dict() for w in candidates])
        match args.action:
            case "float" | "tile":
                await h.set_floating(win.address, args.action == "float")
            case "fullscreen":
                await h.toggle_fullscreen(win.address)
            case "pin":
                await h.set_floating(win.address, True)
                await h.pin(win.address)
            case "minimize":
                await h.minimize(win.address)
            case "move":
                if args.x is None or args.y is None:
                    return ToolResult.failure("move needs x and y")
                await h.set_floating(win.address, True)
                await h.move_resize(win.address, args.x, args.y, None, None)
            case "resize":
                if args.width is None or args.height is None:
                    return ToolResult.failure("resize needs width and height")
                await h.set_floating(win.address, True)
                await h.move_resize(win.address, None, None, args.width, args.height)
        return ToolResult.success(f"{args.action} applied to {win.title}")


class ListApplications(Tool):
    name = "list_applications"
    description = "Search installed applications by name (empty query lists them all)."
    category = "desktop"

    class Args(ToolArgs):
        query: str = ""

    def available(self, s):
        return (s.apps is not None, "application index unavailable")

    async def run(self, args, ctx):
        apps = ctx.services.apps.find(args.query, 15) if args.query else ctx.services.apps.all()
        return ToolResult.success(f"{len(apps)} applications", [a.to_dict() for a in apps[:80]])


class OpenApplication(Tool):
    name = "open_application"
    description = "Launch an installed application by name, e.g. 'firefox', 'terminal', 'file manager', 'zen browser'."
    category = "desktop"
    risk = RiskLevel.REVERSIBLE

    class Args(ToolArgs):
        application: str = Field(min_length=1, max_length=80)

    def available(self, s):
        return (s.apps is not None, "application index unavailable")

    async def run(self, args, ctx):
        s = ctx.services
        matches = s.apps.find(args.application)
        if not matches:
            return ToolResult.failure(f"No installed application matches {args.application!r}.")
        app = matches[0]
        argv = app.argv()
        if not argv:
            return ToolResult.failure(f"{app.name} has an unusable launch command.")
        if app.terminal:
            argv = ["kitty", "--", *argv] if shutil.which("kitty") else argv
        before = {w.address for w in await s.hyprland.windows()} if s.hyprland and s.hyprland.available else None
        process.spawn_detached(argv)
        if before is None:
            return ToolResult.success(f"Started {app.name} (window not verified: no compositor IPC)")
        for _ in range(25):  # verify a new window appears (up to ~5 s)
            await asyncio.sleep(0.2)
            new = [w for w in await s.hyprland.windows() if w.address not in before]
            if new:
                return ToolResult.success(f"Opened {app.name}", new[0].to_dict())
        return ToolResult.success(f"Started {app.name}; no new window appeared yet (it may still be loading or reused an existing window)")


class OpenTarget(ToolArgs):
    target: str = Field(min_length=1, max_length=2048)


class OpenPath(Tool):
    name = "open_path"
    description = "Open a file or directory with its default application (e.g. a folder in the file manager)."
    category = "desktop"
    Args = OpenTarget
    risk = RiskLevel.REVERSIBLE

    def available(self, s):
        return (shutil.which("xdg-open") is not None, "xdg-open not installed")

    def assess(self, args, s):
        path = s.policy.guard.resolve(args.target)
        if s.policy.guard.is_sensitive(path):
            return Assessment(RiskLevel.DESTRUCTIVE, "opens a credentials/keys location")
        return Assessment(self.risk)

    async def run(self, args, ctx):
        path = ctx.services.policy.guard.resolve(args.target)
        if not path.exists():
            return ToolResult.failure(f"{path} does not exist")
        process.spawn_detached(["xdg-open", str(path)])
        return ToolResult.success(f"Opened {path}")


class OpenUrl(Tool):
    name = "open_url"
    description = "Open an http(s) URL in the default browser."
    category = "desktop"
    Args = OpenTarget
    risk = RiskLevel.REVERSIBLE

    def available(self, s):
        return (shutil.which("xdg-open") is not None, "xdg-open not installed")

    async def run(self, args, ctx):
        url = urlparse(args.target)
        if url.scheme not in ("http", "https") or not url.netloc:
            return ToolResult.failure("Only http(s) URLs can be opened.")
        process.spawn_detached(["xdg-open", url.geturl()])
        return ToolResult.success(f"Opened {url.geturl()}")


class SendShortcut(Tool):
    name = "send_shortcut"
    description = "Send a keyboard shortcut to a window, e.g. mods=['CTRL'], key='T'."
    category = "desktop"
    risk = RiskLevel.SENSITIVE

    class Args(ToolArgs):
        mods: list[Literal["SUPER", "SHIFT", "CTRL", "ALT"]] = Field(default_factory=list)
        key: str = Field(pattern=r"^[A-Za-z0-9_]{1,16}$")
        window: str | None = Field(None, description="Target window; default is the focused one")

    def available(self, s):
        return _hypr(s)

    async def run(self, args, ctx):
        address = None
        if args.window:
            win, _ = await match_window(ctx.services, args.window)
            if win is None:
                return ToolResult.failure("No unique window matches.")
            address = win.address
        await ctx.services.hyprland.send_shortcut(list(args.mods), args.key, address)
        return ToolResult.success(f"Sent {'+'.join([*args.mods, args.key])}")


class TypeText(Tool):
    name = "type_text"
    description = "Type text into the focused window (keyboard emulation)."
    category = "desktop"
    risk = RiskLevel.SENSITIVE

    class Args(ToolArgs):
        text: str = Field(min_length=1, max_length=2000)

    def available(self, s):
        return (shutil.which("wtype") is not None, "wtype is not installed (sudo pacman -S wtype)")

    async def run(self, args, ctx):
        result = await process.run(["wtype", "--", args.text], timeout=20)
        return ToolResult.success("Typed text") if result.ok else ToolResult.failure(result.stderr or "wtype failed")


class MoveCursor(Tool):
    name = "move_cursor"
    description = "Move the mouse pointer to absolute screen coordinates. (Clicking needs ydotool, which is not installed.)"
    category = "desktop"
    risk = RiskLevel.SENSITIVE

    class Args(ToolArgs):
        x: int = Field(ge=0, le=20000)
        y: int = Field(ge=0, le=20000)

    def available(self, s):
        return _hypr(s)

    async def run(self, args, ctx):
        try:
            await ctx.services.hyprland.move_cursor(args.x, args.y)
        except HyprlandError as exc:
            return ToolResult.failure(str(exc))
        return ToolResult.success(f"Cursor at {args.x},{args.y}")
