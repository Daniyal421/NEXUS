"""Vision and media tools."""

from __future__ import annotations

import time
from typing import Literal

from pydantic import Field

from nexus.desktop.base import DesktopError as HyprlandError
from nexus.security.policy import Assessment, PermissionDenied, RiskLevel
from nexus.tools.base import Tool, ToolArgs, ToolResult


class SensitiveCaptureRefused(PermissionDenied):
    pass


async def guarded_capture(ctx, target: str):
    """Capture, but never a sensitive-looking window without explicit, separate consent.

    Applies even with ``vision.capture_permission = "allow"``: a focused password
    manager, banking or login window needs its own level-3 approval, and is
    refused outright when nobody is present to approve.
    """
    from nexus.security.approval import ApprovalRequest

    s = ctx.services
    p = s.perception
    title = await p.focused_title()
    if p.looks_sensitive(title):
        if not ctx.interactive:
            s.audit.record(event="denied", tool="screen_capture", args={"window": title}, level=3, reason="sensitive window, no user present")
            raise SensitiveCaptureRefused(f"the focused window ('{title}') looks sensitive; not captured")
        approved = await s.approvals.request(ApprovalRequest(
            tool="screen_capture", summary=f"capture the screen while '{title}' is focused", level=3,
            reason="this window may show passwords, keys or financial data", arguments={"window": title},
        ))
        s.audit.record(event="approval", tool="screen_capture", args={"window": title}, level=3, approved=approved)
        if not approved:
            raise SensitiveCaptureRefused(f"the user declined capturing '{title}'")
    return await p.capture(target)


def _capture_assessment(s, target: str) -> Assessment:
    perm = s.config.vision.capture_permission
    level = RiskLevel.REVERSIBLE if perm == "allow" else RiskLevel.SENSITIVE
    what = "area you select" if target == "area" else target.replace("_", " ")
    return Assessment(level, f"captures the {what} (screen contents are private)")


class AnalyseScreen(Tool):
    name = "analyse_screen"
    description = "See the user's screen. Use for 'what's on my screen', 'explain this error', 'summarise this page', 'what am I looking at'. Captures and analyses the screen or focused window."
    category = "vision"
    risk = RiskLevel.REVERSIBLE
    timeout = 180.0

    class Args(ToolArgs):
        question: str = Field("What is on the screen?", max_length=500)
        target: Literal["screen", "active_window", "area"] = Field("screen", description="'area' lets the user drag a box around the part to look at ('look at this bit', 'what's this here?')")

    def available(self, s):
        if s.perception is None:
            return False, "perception unavailable"
        return s.perception.can_capture

    def assess(self, args, s):
        return _capture_assessment(s, args.target)

    async def run(self, args, ctx):
        p = ctx.services.perception
        note = ""
        cap = await guarded_capture(ctx, args.target)
        try:
            result = await p.analyse(cap.path, args.question)
        finally:
            cap.discard()  # never keep screenshots
        if not result["description"] and not result["ocr_text"]:
            return ToolResult.failure(f"Could not analyse the screen: {result['vision_error']}")
        summary = "screen analysed" + note + (" (OCR only; vision model unavailable)" if result["vision_error"] else "")
        return ToolResult.success(summary, {"window": cap.window_title, **result})


class ReadScreenText(Tool):
    name = "read_screen_text"
    description = "Extract the visible text from the screen or focused window with OCR (fast, no vision model)."
    category = "vision"
    risk = RiskLevel.REVERSIBLE
    timeout = 60.0

    class Args(ToolArgs):
        target: Literal["screen", "active_window", "area"] = "active_window"

    def available(self, s):
        if s.perception is None:
            return False, "perception unavailable"
        return s.perception.can_capture

    def assess(self, args, s):
        return _capture_assessment(s, args.target)

    async def run(self, args, ctx):
        p = ctx.services.perception
        cap = await guarded_capture(ctx, args.target)
        try:
            lines = await p.ocr(cap.path)
        finally:
            cap.discard()
        text = "\n".join(l["text"] for l in lines)
        return ToolResult.success(f"{len(lines)} text lines from {cap.window_title or args.target}", {"window": cap.window_title, "text": text[:8000]})


class FindOnScreen(Tool):
    name = "find_on_screen"
    description = "Locate visible text (e.g. a button label) on screen with OCR and return its coordinates; optionally move the pointer there."
    category = "vision"
    risk = RiskLevel.REVERSIBLE
    timeout = 60.0

    class Args(ToolArgs):
        text: str = Field(min_length=1, max_length=100)
        move_pointer: bool = False

    def available(self, s):
        if s.perception is None:
            return False, "perception unavailable"
        return s.perception.can_capture

    def assess(self, args, s):
        a = _capture_assessment(s, "screen")
        if args.move_pointer:
            return Assessment(max(a.level, RiskLevel.SENSITIVE), "captures the screen and moves the pointer")
        return a

    async def run(self, args, ctx):
        s = ctx.services
        cap = await guarded_capture(ctx, "screen")
        try:
            lines = await s.perception.ocr(cap.path)
        finally:
            cap.discard()
        needle = args.text.casefold()
        hits = [l for l in lines if needle in l["text"].casefold()]
        if not hits:
            return ToolResult.failure(f"{args.text!r} is not visible on screen")
        # Coordinates are relative to the focused monitor; add its offset.
        ox = oy = 0
        if s.desktop and s.desktop.available:
            try:
                mon = next((m for m in await s.desktop.monitors() if m.get("focused")), None)
                if mon:
                    ox, oy = mon.get("x", 0), mon.get("y", 0)
            except Exception:
                pass
        best = hits[0]
        cx, cy = ox + best["x"] + best["w"] // 2, oy + best["y"] + best["h"] // 2
        if args.move_pointer and s.desktop and s.desktop.available:
            try:
                await s.desktop.move_cursor(cx, cy)
            except HyprlandError as exc:
                return ToolResult.failure(str(exc))
        return ToolResult.success(f"found {best['text']!r} at {cx},{cy}" + (" (pointer moved; clicking is not supported without ydotool)" if args.move_pointer else ""), {"matches": [{**h, "center": [ox + h["x"] + h["w"] // 2, oy + h["y"] + h["h"] // 2]} for h in hits[:5]]})


class AnalyseImage(Tool):
    name = "analyse_image"
    description = "Analyse an image file: describe it, answer a question, extract text (OCR), list metadata."
    category = "vision"
    timeout = 180.0

    class Args(ToolArgs):
        path: str
        question: str = Field("Describe this image.", max_length=500)

    def available(self, s):
        return (s.perception is not None and s.config.vision.enabled, "vision disabled")

    def assess(self, args, s):
        path = s.policy.guard.resolve(args.path)
        if s.policy.guard.is_sensitive(path):
            return Assessment(RiskLevel.DESTRUCTIVE, "file is in a credentials location")
        return Assessment(RiskLevel.READ_ONLY)

    async def run(self, args, ctx):
        from PIL import Image

        path = ctx.services.policy.guard.resolve(args.path)
        if not path.is_file():
            return ToolResult.failure(f"{path} does not exist")
        try:
            with Image.open(path) as im:
                meta = {"format": im.format, "size": f"{im.width}x{im.height}", "mode": im.mode}
        except Exception:
            return ToolResult.failure("not a readable image")
        result = await ctx.services.perception.analyse(path, args.question)
        return ToolResult.success(f"analysed {path.name}", {"metadata": meta, **result})


class CompareImages(Tool):
    name = "compare_images"
    description = "Compare two image files: pixel difference percentage and changed region."
    category = "vision"
    timeout = 60.0

    class Args(ToolArgs):
        first: str
        second: str

    async def run(self, args, ctx):
        import numpy as np
        from PIL import Image, ImageChops

        g = ctx.services.policy.guard
        a, b = g.resolve(args.first), g.resolve(args.second)
        with Image.open(a) as ia, Image.open(b) as ib:
            ia, ib = ia.convert("RGB"), ib.convert("RGB")
            if ia.size != ib.size:
                ib = ib.resize(ia.size)
            diff = ImageChops.difference(ia, ib)
            arr = np.asarray(diff).sum(axis=2)
            changed = float((arr > 30).mean() * 100)
            box = diff.getbbox()
        return ToolResult.success(f"{changed:.1f}% of pixels differ", {"changed_percent": round(changed, 2), "changed_region": box, "size": ia.size})


class CaptureScreenshot(Tool):
    name = "save_screenshot"
    description = "Save a screenshot of the screen or focused window to a file in ~/Pictures/Screenshots."
    category = "media"
    risk = RiskLevel.REVERSIBLE

    class Args(ToolArgs):
        target: Literal["screen", "active_window", "area"] = Field("screen", description="'area' lets the user drag a box around the part to look at ('look at this bit', 'what's this here?')")

    def available(self, s):
        if s.perception is None:
            return False, "perception unavailable"
        return s.perception.can_capture

    def assess(self, args, s):
        return _capture_assessment(s, args.target)

    async def run(self, args, ctx):
        from datetime import datetime
        from pathlib import Path
        import shutil

        cap = await guarded_capture(ctx, args.target)
        dest_dir = Path.home() / "Pictures" / "Screenshots"
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / f"nexus-{datetime.now():%Y%m%d-%H%M%S}.png"
        shutil.move(str(cap.path), dest)
        return ToolResult.success(f"Saved {dest}")


class TranscribeAudio(Tool):
    name = "transcribe_audio"
    description = "Transcribe an audio file (wav, mp3, flac, ogg) to text with whisper.cpp."
    category = "media"
    timeout = 620.0

    class Args(ToolArgs):
        path: str

    def available(self, s):
        return (s.stt is not None and s.stt.available, "whisper.cpp unavailable")

    async def run(self, args, ctx):
        path = ctx.services.policy.guard.resolve(args.path)
        if not path.is_file():
            return ToolResult.failure(f"{path} does not exist")
        text = await ctx.services.stt.transcribe_file(path)
        return ToolResult.success(f"{len(text.split())} words", text[:20000])


class WatchScreen(Tool):
    name = "watch_screen"
    description = ("Keep an eye on the screen for a while and say when something appears: 'tell me when the export "
                   "finishes', 'watch for an error'. look_for = words to spot with OCR (e.g. ['Export complete', 'Done']); "
                   "question = a yes/no question for the vision model instead (slower). Expires after `minutes` "
                   "(max 120). action 'stop' ends it, 'status' says what it's watching for.")
    category = "vision"
    risk = RiskLevel.SENSITIVE
    timeout = 20.0

    class Args(ToolArgs):
        action: Literal["start", "stop", "status"] = "start"
        goal: str = Field("", max_length=160, description="what the user wants to know, in their words")
        look_for: list[str] = Field(default_factory=list, max_length=8)
        question: str = Field("", max_length=300)
        interval_seconds: int = Field(30, ge=10, le=600)
        minutes: int = Field(30, ge=1, le=120)

    def available(self, s):
        if s.perception is None:
            return False, "perception unavailable"
        return s.perception.can_capture

    def assess(self, args, s):
        if args.action != "start":
            return Assessment(RiskLevel.READ_ONLY, "screen watch " + args.action)
        if s.config.vision.capture_permission == "deny":
            raise PermissionDenied("screen capture is denied in settings")
        return Assessment(RiskLevel.SENSITIVE, f"looks at your screen every {args.interval_seconds} s for up to "
                                               f"{args.minutes} min (each screenshot is deleted right after)")

    def describe(self, args):
        return f"watch the screen: {args.goal or ', '.join(args.look_for) or args.question}"[:160] if args.action == "start" else f"screen watch: {args.action}"

    async def run(self, args, ctx):
        from nexus.vision.observe import Observer

        s = ctx.services
        obs: Observer = s.extras.setdefault("observer", Observer(s))
        if args.action == "status":
            sess = obs.session
            if not obs.on or sess is None:
                return ToolResult.success("not watching the screen")
            left = max(0, int((sess.ends_at - time.time()) / 60))
            return ToolResult.success(f"watching for “{sess.goal}”, {sess.looks} looks so far, {left} min left")
        if args.action == "stop":
            was = obs.on
            await obs.stop(quiet=True)
            return ToolResult.success("Stopped watching the screen" if was else "I wasn't watching the screen")
        if not args.look_for and not args.question:
            return ToolResult.failure("tell me what to look for (look_for words) or a yes/no question")
        sess = await obs.start(args.goal or ", ".join(args.look_for) or args.question, args.look_for, args.question,
                               args.interval_seconds, args.minutes)
        return ToolResult.success(f"Watching the screen every {int(sess.interval)} s for up to {args.minutes} min; "
                                  "I'll tell you when I see it")


class PointAt(Tool):
    name = "point_at"
    description = ("Show the user where something is on their screen during a walkthrough: 'where do I click to export?', "
                   "'which button is Settings?'. target = the visible text of the control (e.g. 'Export'). Draws a "
                   "ring around it for a few seconds (or moves the pointer there with move_pointer=true). Never clicks.")
    category = "vision"
    risk = RiskLevel.REVERSIBLE
    timeout = 60.0

    class Args(ToolArgs):
        target: str = Field(min_length=1, max_length=80)
        move_pointer: bool = False

    def available(self, s):
        if s.perception is None:
            return False, "perception unavailable"
        return s.perception.can_capture

    def assess(self, args, s):
        return _capture_assessment(s, "screen")

    def describe(self, args):
        return f"point at “{args.target}”"

    async def run(self, args, ctx):
        from nexus.core.events import Event
        from nexus.vision.pointing import best_match

        s = ctx.services
        monitor, scale, origin = "", 1.0, (0, 0)
        try:
            mons = await s.desktop.monitors() if hasattr(s.desktop, "monitors") else []
            mon = next((m for m in mons if m.get("focused")), None)
            if mon:
                monitor, scale = mon.get("name", ""), float(mon.get("scale", 1) or 1)
                origin = (int(mon.get("x", 0)), int(mon.get("y", 0)))
        except Exception:
            pass
        cap = await guarded_capture(ctx, "screen")
        try:
            lines = await s.perception.ocr(cap.path)
        finally:
            cap.discard()
        hit = best_match(lines, args.target)
        if hit is None:
            seen = ", ".join(sorted({l["text"] for l in lines if 2 < len(l["text"]) < 30})[:12])
            return ToolResult.failure(f"I can't see “{args.target}” on the screen" + (f". Visible labels include: {seen}" if seen else ""))
        box = {k: round(hit[k] / scale) for k in ("x", "y", "w", "h")}
        centre = (origin[0] + box["x"] + box["w"] // 2, origin[1] + box["y"] + box["h"] // 2)
        where = _where(box, lines, scale)
        moved = False
        overlay = type(s.desktop).__name__ == "Hyprland"  # the NEXUS shell can draw over apps there
        if (args.move_pointer or not overlay) and s.desktop and hasattr(s.desktop, "move_cursor"):
            try:
                await s.desktop.move_cursor(*centre)
                moved = True
            except Exception:
                pass
        await s.bus.publish(Event("ui.point", {"monitor": monitor, **box, "label": hit["text"]}, source="vision"))
        return ToolResult.success(f"“{hit['text']}” is {where}" + (" (pointer moved there)" if moved else " (highlighted on screen)"),
                                  {"box": box, "monitor": monitor, "centre": centre})


def _where(box: dict, lines: list[dict], scale: float) -> str:
    """'near the top right' from the box's place on the screen."""
    width = max((l["x"] + l["w"] for l in lines), default=1) / scale or 1
    height = max((l["y"] + l["h"] for l in lines), default=1) / scale or 1
    cx, cy = (box["x"] + box["w"] / 2) / width, (box["y"] + box["h"] / 2) / height
    v = "top" if cy < 0.33 else "bottom" if cy > 0.66 else "middle"
    h = "left" if cx < 0.33 else "right" if cx > 0.66 else "centre"
    return f"near the {v} {h}" if (v, h) != ("middle", "centre") else "in the middle of the screen"
