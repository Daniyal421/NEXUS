"""Voice activity detection and utterance segmentation.

Uses the Silero VAD model bundled with openWakeWord (ONNX, CPU, ~1 ms per
frame); falls back to an adaptive energy detector if it cannot load.
"""

from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass, field

import numpy as np

from nexus.voice.audio_io import FRAME, SAMPLE_RATE

log = logging.getLogger("nexus.voice.vad")


class SileroVAD:
    def __init__(self) -> None:
        from openwakeword.vad import VAD

        self._vad = VAD()

    def score(self, frame: np.ndarray) -> float:
        return float(self._vad.predict(frame, frame_size=640))

    def reset(self) -> None:
        self._vad.reset_states()


class EnergyVAD:
    """Fallback: speech when RMS rises well above an adaptive noise floor."""

    def __init__(self) -> None:
        self.floor = 200.0

    def score(self, frame: np.ndarray) -> float:
        rms = float(np.sqrt(np.mean(frame.astype(np.float32) ** 2)))
        self.floor = 0.995 * self.floor + 0.005 * min(rms, self.floor * 3)
        return float(np.clip((rms / max(self.floor, 50.0) - 1.5) / 3.0, 0, 1))

    def reset(self) -> None:
        pass


def make_vad():
    try:
        return SileroVAD()
    except Exception as exc:
        log.warning("Silero VAD unavailable (%s); using energy VAD", exc)
        return EnergyVAD()


@dataclass
class Segmenter:
    """Turns a frame stream into utterances.

    ``sensitivity`` 0..1 maps to the speech-probability threshold. Utterances
    are capped at ``max_seconds`` so buffers never grow without bound.
    """

    vad: object
    sensitivity: float = 0.5
    end_silence: float = 0.8
    max_seconds: float = 15.0
    preroll_frames: int = 4
    min_speech_frames: int = 3
    _pre: deque = field(default_factory=lambda: deque(maxlen=4))
    _frames: list = field(default_factory=list)
    _speech: int = 0
    _silence: int = 0
    active: bool = False
    last_score: float = 0.0

    @property
    def threshold(self) -> float:
        return float(np.clip(0.8 - 0.6 * self.sensitivity, 0.15, 0.85))

    def reset(self) -> None:
        self._pre.clear()
        self._frames.clear()
        self._speech = self._silence = 0
        self.active = False
        self.vad.reset()  # type: ignore[attr-defined]

    def feed(self, frame: np.ndarray) -> np.ndarray | None:
        """Returns a complete utterance when one ends, else None."""
        score = self.vad.score(frame)  # type: ignore[attr-defined]
        self.last_score = score
        speaking = score >= self.threshold
        if not self.active:
            self._pre.append(frame)
            if speaking:
                self._speech += 1
                if self._speech >= 1:
                    self.active = True
                    self._frames = list(self._pre)
                    self._silence = 0
            else:
                self._speech = 0
            return None

        self._frames.append(frame)
        if speaking:
            self._speech += 1
            self._silence = 0
        else:
            self._silence += 1
        too_long = len(self._frames) * FRAME >= self.max_seconds * SAMPLE_RATE
        ended = self._silence * FRAME >= self.end_silence * SAMPLE_RATE
        if ended or too_long:
            frames, speech = self._frames, self._speech
            self._frames, self._speech, self._silence, self.active = [], 0, 0, False
            self._pre.clear()
            if speech >= self.min_speech_frames:
                return np.concatenate(frames)
        return None
