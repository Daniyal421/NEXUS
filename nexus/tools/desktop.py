"""Desktop tools: applications, windows, workspaces, input (via the Hyprland adapter)."""

from __future__ import annotations

import asyncio
import re
import shutil
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field

from nexus.core import process
from nexus.desktop.base import DesktopError as HyprlandError, Window
from nexus.security.policy import Assessment, RiskLevel
from nexus.tools.base import Tool, ToolArgs, ToolContext, ToolResult


def _hypr(services) -> tuple[bool, str]:
    return (services.desktop is not None and services.desktop.available, "no supported desktop (Hyprland or KDE Plasma) is running")


async def match_window(services, query: str) -> tuple[Window | None, list[Window]]:
    """Resolve a window from an address, class or title fragment."""
    windows = await services.desktop.windows()
    q = query.strip().casefold()
    exact = [w for w in windows if w.address.casefold() == q]
    if exact:
        return exact[0], exact
    scored = []
    for w in windows:
        cls, title = w.app_class.casefold(), w.title.casefold()
        if q in (cls, title, cls.rsplit(".", 1)[-1]):  # 'kate' == 'org.kde.kate'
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
        windows = await ctx.services.desktop.windows()
        data = [w.to_dict() for w in windows]
        return ToolResult.success(f"{len(data)} open windows", data)


class ActiveWindow(Tool):
    name = "get_active_window"
    description = "Return the currently focused window."
    category = "desktop"

    def available(self, s):
        return _hypr(s)

    async def run(self, args, ctx):
        w = await ctx.services.desktop.active_window()
        return ToolResult.success("no focused window" if w is None else f"focused: {w.title}", w.to_dict() if w else None)


class ListWorkspaces(Tool):
    name = "list_workspaces"
    description = "List workspaces with their window counts and the active one."
    category = "desktop"

    def available(self, s):
        return _hypr(s)

    async def run(self, args, ctx):
        h = ctx.services.desktop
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
        h = ctx.services.desktop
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
        await ctx.services.desktop.close(win.address)
        for _ in range(10):  # verify instead of assuming
            await asyncio.sleep(0.2)
            if not any(w.address == win.address for w in await ctx.services.desktop.windows()):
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
        await ctx.services.desktop.switch_workspace(args.workspace)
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
        await ctx.services.desktop.move_to_workspace(win.address, args.workspace)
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
        h = ctx.services.desktop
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
        before = {w.address for w in await s.desktop.windows()} if s.desktop and s.desktop.available else None
        process.spawn_detached(argv)
        if before is None:
            return ToolResult.success(f"Started {app.name} (window not verified: no compositor IPC)")
        for _ in range(25):  # verify a new window appears (up to ~5 s)
            await asyncio.sleep(0.2)
            new = [w for w in await s.desktop.windows() if w.address not in before]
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
        return (_opener() is not None, "xdg-open not installed")

    def assess(self, args, s):
        path = s.policy.guard.resolve(args.target)
        if s.policy.guard.is_sensitive(path):
            return Assessment(RiskLevel.DESTRUCTIVE, "opens a credentials/keys location")
        return Assessment(self.risk)

    async def run(self, args, ctx):
        path = ctx.services.policy.guard.resolve(args.target)
        if not path.exists():
            return ToolResult.failure(f"{path} does not exist")
        process.spawn_detached([_opener(), str(path)])
        return ToolResult.success(f"Opened {path}")


class OpenUrl(Tool):
    name = "open_url"
    description = "Open a website or http(s) URL in the browser (Zen), e.g. 'youtube.com' or 'https://example.com/page'."
    category = "desktop"
    risk = RiskLevel.REVERSIBLE
    timeout = 40.0

    class Args(ToolArgs):
        target: str = Field(min_length=1, max_length=2048, description="URL or domain, e.g. 'youtube.com'")
        new_tab: bool = Field(True, description="Open in a new tab (false = replace the current tab)")

    def available(self, s):
        if s.browser is not None and s.browser.installed():
            return True, ""
        return (_opener() is not None, "xdg-open not installed")

    async def run(self, args, ctx):
        from nexus.desktop.browser import BrowserError, normalise_url, short_url

        url = normalise_url(args.target)
        if url is None:
            return ToolResult.failure("Only http(s) web addresses can be opened (e.g. 'youtube.com').")
        b = ctx.services.browser
        if b is not None and b.installed():
            try:
                tab = await b.open(url, new_tab=args.new_tab)
                return ToolResult.success(f"Opened {tab.title or short_url(tab.url)} in tab {tab.number}")
            except BrowserError as exc:
                fallback = f" (browser control unavailable: {exc})"
        else:
            fallback = ""
        process.spawn_detached([_opener(), url])
        return ToolResult.success(f"Asked the default browser to open {url}{fallback}; not verified.")


# Terminals: typed text followed by Enter runs a shell command.
TERMINAL_CLASSES = re.compile(
    r"kitty|alacritty|foot|wezterm|konsole|gnome-terminal|xterm|ghostty|terminator|tilix|st-256color|urxvt|warp|blackbox|ptyxis|rio",
    re.IGNORECASE,
)


async def _focused_class(services, window: str | None = None) -> str:
    h = services.desktop
    if h is None or not h.available:
        return ""
    if window:
        win, _ = await match_window(services, window)
    else:
        win = await h.active_window()
    return win.app_class if win else ""


def _commit_risk(app_class: str, what: str) -> Assessment:
    if TERMINAL_CLASSES.search(app_class or ""):
        return Assessment(RiskLevel.DESTRUCTIVE, f"{what} in a terminal ({app_class}) — this runs a command")
    return Assessment(RiskLevel.SENSITIVE, f"{what} in {app_class or 'the focused window'} — may send or submit something")


class SendShortcut(Tool):
    name = "send_shortcut"
    description = "Press a key or keyboard shortcut in a window, e.g. mods=['CTRL'], key='T'; key='Return' for Enter, 'Escape', 'Tab'."
    category = "desktop"
    risk = RiskLevel.REVERSIBLE

    class Args(ToolArgs):
        mods: list[Literal["SUPER", "SHIFT", "CTRL", "ALT"]] = Field(default_factory=list)
        key: str = Field(pattern=r"^[A-Za-z0-9_]{1,16}$")
        window: str | None = Field(None, description="Target window; default is the focused one")

    def available(self, s):
        return _hypr(s)

    def assess(self, args, s):
        if "SUPER" in args.mods:
            return Assessment(RiskLevel.SENSITIVE, "SUPER shortcuts trigger compositor bindings")
        if args.key.casefold() in ("return", "kp_enter", "enter"):
            return Assessment(RiskLevel.SENSITIVE, "presses Enter (may submit or send)")
        if args.key.casefold() in ("q", "w", "f4") and args.mods:
            return Assessment(RiskLevel.SENSITIVE, "may close a window or application")
        return Assessment(self.risk)

    async def refine(self, args, s, assessment):
        if args.key.casefold() in ("return", "kp_enter", "enter"):
            return _commit_risk(await _focused_class(s, args.window), "presses Enter")
        return assessment

    async def run(self, args, ctx):
        address = None
        if args.window:
            win, _ = await match_window(ctx.services, args.window)
            if win is None:
                return ToolResult.failure("No unique window matches.")
            address = win.address
        await ctx.services.desktop.send_shortcut(list(args.mods), args.key, address)
        return ToolResult.success(f"Sent {'+'.join([*args.mods, args.key])}")


class TypeText(Tool):
    name = "type_text"
    description = (
        "Type text into the focused window of any application (keyboard emulation). "
        "For web pages prefer browser_type. A trailing newline presses Enter."
    )
    category = "desktop"
    risk = RiskLevel.REVERSIBLE
    timeout = 60.0

    class Args(ToolArgs):
        text: str = Field(min_length=1, max_length=4000)
        window: str | None = Field(None, description="Focus this window first (class or title); default the focused one")

    def available(self, s):
        if s.desktop is None:
            return False, "no supported desktop is running"
        return s.desktop.input_ready()

    def assess(self, args, s):
        # Static floor in case the live check below can't run.
        if "\n" in args.text:
            return Assessment(RiskLevel.SENSITIVE, "types text that includes Enter")
        return Assessment(self.risk)

    async def refine(self, args, s, assessment):
        app = await _focused_class(s, args.window)
        if "\n" in args.text:
            return _commit_risk(app, "types text with Enter")
        if TERMINAL_CLASSES.search(app or ""):
            return Assessment(RiskLevel.SENSITIVE, f"types into a terminal ({app})")
        return Assessment(assessment.level, f"types into {app or 'the focused window'}")

    async def run(self, args, ctx):
        if args.window:
            win, _ = await match_window(ctx.services, args.window)
            if win is None:
                return ToolResult.failure(f"No unique window matches {args.window!r}.")
            await ctx.services.desktop.focus(win.address)
            await asyncio.sleep(0.15)
            active = await ctx.services.desktop.active_window()
            if not active or active.address != win.address:
                return ToolResult.failure(f"Couldn't focus {win.title}, so nothing was typed.")
        try:
            await ctx.services.desktop.type_text(args.text)
        except HyprlandError as exc:
            return ToolResult.failure(str(exc))
        return ToolResult.success("Typed the text")


class MoveCursor(Tool):
    name = "move_cursor"
    description = "Move the mouse pointer to absolute screen coordinates."
    category = "desktop"
    risk = RiskLevel.REVERSIBLE

    class Args(ToolArgs):
        x: int = Field(ge=0, le=20000)
        y: int = Field(ge=0, le=20000)

    def available(self, s):
        return _hypr(s)

    async def run(self, args, ctx):
        try:
            await ctx.services.desktop.move_cursor(args.x, args.y)
        except HyprlandError as exc:
            return ToolResult.failure(str(exc))
        return ToolResult.success(f"Cursor at {args.x},{args.y}")


def _pointer(s) -> tuple[bool, str]:
    if not (s.desktop is not None and s.desktop.available):
        return False, "no supported desktop is running"
    return s.desktop.pointer_ready()


async def _click_at(services, x: int, y: int, button: str, double: bool) -> ToolResult:
    await services.desktop.move_cursor(x, y)
    await asyncio.sleep(0.05)
    for _ in range(2 if double else 1):
        try:
            await services.desktop.click(button)
        except HyprlandError as exc:
            return ToolResult.failure(str(exc))
    return ToolResult.success(f"{'Double-c' if double else 'C'}licked {button} at {x},{y}")


class MouseClick(Tool):
    name = "mouse_click"
    description = "Click the mouse at absolute screen coordinates (left, right or middle button). Prefer click_on_screen or browser_click."
    category = "desktop"
    risk = RiskLevel.SENSITIVE

    class Args(ToolArgs):
        x: int = Field(ge=0, le=20000)
        y: int = Field(ge=0, le=20000)
        button: Literal["left", "right", "middle"] = "left"
        double: bool = False

    def available(self, s):
        return _pointer(s)

    async def run(self, args, ctx):
        return await _click_at(ctx.services, args.x, args.y, args.button, args.double)


class ClickOnScreen(Tool):
    name = "click_on_screen"
    description = (
        "Click a button, menu item or label in ANY application by the text shown on it: "
        "takes a screenshot, finds the text with OCR and clicks it. For web pages use browser_click instead."
    )
    category = "desktop"
    risk = RiskLevel.SENSITIVE
    timeout = 60.0

    class Args(ToolArgs):
        text: str = Field(min_length=1, max_length=80, description="Visible text to click, e.g. 'Save' or 'File'")
        occurrence: int = Field(1, ge=1, le=20, description="Which match, top-to-bottom, if the text appears more than once")
        button: Literal["left", "right", "middle"] = "left"
        double: bool = False

    def available(self, s):
        ok, why = _pointer(s)
        if not ok:
            return ok, why
        if s.perception is None:
            return False, "perception unavailable"
        return s.perception.can_capture

    def assess(self, args, s):
        from nexus.tools.browser import COMMIT_WORDS

        if COMMIT_WORDS.search(args.text):
            return Assessment(RiskLevel.DESTRUCTIVE, f"clicks '{args.text}', which may send, buy, post or delete something")
        return Assessment(self.risk, f"screenshots the screen and clicks '{args.text}'")

    async def run(self, args, ctx):
        from nexus.tools.vision_tools import guarded_capture

        s = ctx.services
        cap = await guarded_capture(ctx, "screen")
        try:
            lines = await s.perception.ocr(cap.path)
        finally:
            cap.discard()
        q = " ".join(args.text.casefold().split())
        def score(line):
            t = " ".join(line["text"].casefold().split())
            return 3 if t == q else 2 if t.startswith(q) else 1 if q in t else 0
        hits = sorted((l for l in lines if score(l)), key=lambda l: (-score(l), l["y"], l["x"]))
        best = [l for l in hits if score(l) == score(hits[0])] if hits else []
        best.sort(key=lambda l: (l["y"], l["x"]))
        if len(best) < args.occurrence:
            near = ", ".join(sorted({l["text"] for l in lines if len(l["text"]) < 40})[:25])
            return ToolResult.failure(f"Couldn't find {args.text!r} on screen. Visible text includes: {near}")
        line = best[args.occurrence - 1]
        # OCR coordinates are in screenshot pixels of the focused monitor.
        mx = my = 0
        scale = 1.0
        try:
            mon = next((m for m in await s.desktop.monitors() if m.get("focused")), None)
            if mon:
                mx, my, scale = int(mon.get("x", 0)), int(mon.get("y", 0)), float(mon.get("scale", 1) or 1)
        except Exception:
            pass
        text = line["text"]
        # Centre of the matched substring, approximated by character position.
        start = max(0, text.casefold().find(q.split()[0])) if q.split() else 0
        frac = (start + len(q) / 2) / max(1, len(text)) if text else 0.5
        px = line["x"] + line["w"] * min(max(frac, 0.0), 1.0)
        py = line["y"] + line["h"] / 2
        x, y = round(mx + px / scale), round(my + py / scale)
        result = await _click_at(s, x, y, args.button, args.double)
        if result.ok:
            result.summary = f"Clicked “{text}” at {x},{y}" + (f" (match {args.occurrence} of {len(best)})" if len(best) > 1 else "")
        return result


def _opener():
    from nexus.platform import opener

    return opener()
