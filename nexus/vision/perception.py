"""Perception: screen capture (grim), OCR (RapidOCR), vision-model analysis.

Screenshots are written to a private temp file, analysed, and deleted
immediately; nothing is stored. Capture is governed by
``vision.capture_permission`` (ask / allow / deny), and windows whose titles
suggest secrets escalate to level-3 approval.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from nexus.ai.provider import ChatMessage, ProviderError, collect
from nexus.core import process
from nexus.core.events import Event, EventType

if TYPE_CHECKING:
    from nexus.app.services import Services

log = logging.getLogger("nexus.vision")

SENSITIVE_TITLES = re.compile(
    r"password|passwort|keepass|bitwarden|1password|lastpass|proton pass|private browsing|incognito|"
    r"bank|login|sign in|2fa|authenticator|seed phrase|wallet|\.env|id_rsa|secret",
    re.IGNORECASE,
)


@dataclass(slots=True)
class Capture:
    path: Path
    target: str
    window_title: str = ""
    width: int = 0
    height: int = 0

    def discard(self) -> None:
        self.path.unlink(missing_ok=True)


class Perception:
    def __init__(self, services: "Services") -> None:
        self.s = services
        self._ocr: Any = None
        self._ocr_lock = asyncio.Lock()

    @property
    def can_capture(self) -> tuple[bool, str]:
        cfg = self.s.config.vision
        if not cfg.enabled:
            return False, "vision is disabled in settings"
        if cfg.capture_permission == "deny":
            return False, "screen capture is denied in settings"
        if not shutil.which("grim"):
            return False, "grim is not installed"
        return True, ""

    async def focused_title(self) -> str:
        h = self.s.hyprland
        if h and h.available:
            try:
                w = await h.active_window()
                return w.title if w else ""
            except Exception:
                return ""
        return ""

    def looks_sensitive(self, title: str) -> bool:
        return bool(SENSITIVE_TITLES.search(title))

    async def capture(self, target: Literal["screen", "active_window"] = "screen") -> Capture:
        ok, why = self.can_capture
        if not ok:
            raise RuntimeError(why)
        tmpdir = self.s.config.paths.cache_dir / "vision"
        tmpdir.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, name = tempfile.mkstemp(prefix="cap-", suffix=".png", dir=tmpdir)
        __import__("os").close(fd)
        path = Path(name)
        argv = ["grim"]
        title = ""
        h = self.s.hyprland
        if target == "active_window" and h and h.available:
            w = await h.active_window()
            if w:
                title = w.title
                argv += ["-g", f"{w.at[0]},{w.at[1]} {w.size[0]}x{w.size[1]}"]
        elif h and h.available:
            # Capture only the focused monitor.
            try:
                mon = next((m for m in await h.monitors() if m.get("focused")), None)
                if mon:
                    argv += ["-o", mon["name"]]
            except Exception:
                pass
            title = await self.focused_title()
        argv.append(str(path))
        r = await process.run(argv, timeout=10)
        if not r.ok or not path.exists() or path.stat().st_size == 0:
            path.unlink(missing_ok=True)
            raise RuntimeError(f"screen capture failed: {r.stderr.strip()[:200]}")
        await self.s.bus.publish(Event("vision.captured", {"target": target, "window": title}, source="vision"))
        return Capture(path, target, title)

    # ── OCR ──────────────────────────────────────────────────────────────
    async def ocr(self, image: Path) -> list[dict[str, Any]]:
        async with self._ocr_lock:
            if self._ocr is None:
                def load():
                    from rapidocr_onnxruntime import RapidOCR

                    return RapidOCR()
                self._ocr = await asyncio.to_thread(load)
            result, _ = await asyncio.to_thread(self._ocr, str(image))
        lines = []
        for box, text, conf in result or []:
            if float(conf) < 0.5:
                continue
            xs, ys = [p[0] for p in box], [p[1] for p in box]
            lines.append({"text": text, "confidence": round(float(conf), 2), "x": int(min(xs)), "y": int(min(ys)), "w": int(max(xs) - min(xs)), "h": int(max(ys) - min(ys))})
        lines.sort(key=lambda l: (l["y"] // 12, l["x"]))
        return lines

    # ── vision model ─────────────────────────────────────────────────────
    @staticmethod
    def _encode(image: Path, max_side: int = 1280) -> str:
        from PIL import Image

        with Image.open(image) as im:
            im = im.convert("RGB")
            im.thumbnail((max_side, max_side))
            import io

            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=85)
        return base64.b64encode(buf.getvalue()).decode()

    async def describe(self, image: Path, question: str, *, ocr_text: str = "") -> str:
        models = self.s.models
        if models is None:
            raise RuntimeError("no model manager")
        vision_model = await models.vision_model(self.s.config.vision.model)
        if not vision_model:
            raise RuntimeError("no vision-capable model installed (try: ollama pull gemma3:4b)")
        if self.s.config.vision.unload_chat_model and vision_model != models.active:
            try:
                await models.provider.unload(models.active)  # make room on a 4 GB GPU
            except ProviderError:
                pass
        encoded = await asyncio.to_thread(self._encode, image)
        prompt = question.strip() or "Describe what is on this screen."
        if ocr_text:
            prompt += f"\n\nText detected by OCR (may contain errors):\n{ocr_text[:3000]}"
        try:
            result = await collect(models.provider.stream_chat(
                vision_model,
                [ChatMessage("system", "You analyse screenshots and images for a desktop assistant. Be specific and factual; quote visible text exactly; say when something is unclear."),
                 ChatMessage("user", prompt, images=[encoded])],
                options=models.options(temperature=0.2, max_output_tokens=600, keep_alive="0"),
            ))
        finally:
            pass
        await self.s.bus.publish(Event(EventType.VISION_COMPLETED, {"model": vision_model, "chars": len(result.text)}, source="vision"))
        return result.text.strip()

    async def analyse(self, image: Path, question: str, *, use_ocr: bool | None = None) -> dict[str, Any]:
        use_ocr = self.s.config.vision.ocr if use_ocr is None else use_ocr
        ocr_lines = await self.ocr(image) if use_ocr else []
        ocr_text = "\n".join(l["text"] for l in ocr_lines)
        description = ""
        error = None
        try:
            description = await self.describe(image, question, ocr_text=ocr_text)
        except Exception as exc:
            error = str(exc)
            log.warning("Vision model unavailable: %s", exc)
        return {"description": description, "ocr_text": ocr_text[:6000], "vision_error": error}
