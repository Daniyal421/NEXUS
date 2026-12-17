"""Piper text-to-speech with sentence streaming."""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path

import numpy as np

from nexus.core.config import TTSConfig

log = logging.getLogger("nexus.voice.tts")

_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+|\n{2,}")


def speakable(text: str) -> str:
    """Strip markdown/code/URLs so the voice doesn't read syntax aloud."""
    text = re.sub(r"```.*?```", " (code omitted) ", text, flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"https?://\S+", "a link", text)
    text = re.sub(r"[*_#>|]+", "", text)
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.M)
    text = re.sub(r"^\s*\d+\.\s+", "", text, flags=re.M)
    text = text.replace("~/", "home slash ")
    return " ".join(text.split())


class SentenceBuffer:
    """Accumulates streamed text and releases complete sentences."""

    def __init__(self, min_chars: int = 12) -> None:
        self.buf = ""
        self.min_chars = min_chars

    def push(self, text: str) -> list[str]:
        self.buf += text
        parts = _SENTENCE_END.split(self.buf)
        if len(parts) <= 1:
            return []
        ready, self.buf = parts[:-1], parts[-1]
        out, carry = [], ""
        for p in ready:
            carry = f"{carry} {p}".strip()
            if len(carry) >= self.min_chars:
                out.append(carry)
                carry = ""
        if carry:
            self.buf = f"{carry} {self.buf}".strip()
        return out

    def flush(self) -> str:
        text, self.buf = self.buf.strip(), ""
        return text


class PiperTTS:
    def __init__(self, config: TTSConfig) -> None:
        self.config = config
        self._voice = None
        self.sample_rate = 22050

    @property
    def available(self) -> tuple[bool, str]:
        if not self.config.enabled:
            return False, "speech output disabled"
        path = Path(self.config.voice_path).expanduser()
        if not path.is_file():
            return False, f"voice not found: {path}"
        try:
            import piper  # noqa: F401
        except ImportError:
            return False, "piper-tts not installed"
        return True, path.name

    async def load(self) -> None:
        if self._voice is not None:
            return
        from piper import PiperVoice

        path = Path(self.config.voice_path).expanduser()
        self._voice = await asyncio.to_thread(PiperVoice.load, str(path))
        self.sample_rate = self._voice.config.sample_rate
        log.info("Piper voice %s loaded (%d Hz)", path.name, self.sample_rate)

    def _synth(self, text: str) -> np.ndarray:
        from piper import SynthesisConfig

        cfg = SynthesisConfig(length_scale=1.0 / max(0.5, min(2.0, self.config.speed)), volume=1.0)
        chunks = [c.audio_int16_array for c in self._voice.synthesize(text, syn_config=cfg)]  # type: ignore[union-attr]
        return np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.int16)

    async def synthesize(self, text: str) -> np.ndarray:
        await self.load()
        text = speakable(text)
        if not text:
            return np.zeros(0, dtype=np.int16)
        return await asyncio.to_thread(self._synth, text)
