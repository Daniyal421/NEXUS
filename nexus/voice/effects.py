"""Optional effects on NEXUS's voice (``voice.tts.effect`` or per mode): applied to each sentence
after it is synthesised, so they work with every engine, local or ElevenLabs.

- ``radio``: a tinny two-way-radio band with a little grit
- ``reverb``: a small room
- ``jarvis``: a faint metallic, slightly doubled "AI system" sheen
- ``helmet``: muffled, as if from inside a helmet
"""
from __future__ import annotations

import numpy as np

EFFECTS = ("", "radio", "reverb", "jarvis", "helmet")


def _to_float(audio: np.ndarray) -> tuple[np.ndarray, bool]:
    if audio.dtype == np.int16:
        return audio.astype(np.float32) / 32768.0, True
    return audio.astype(np.float32, copy=False), False


def _back(audio: np.ndarray, was_int: bool, peak: float) -> np.ndarray:
    m = float(np.max(np.abs(audio))) if audio.size else 0.0
    if m > 0:
        audio = audio * (min(peak, 0.98) / m)  # keep the original loudness, never clip
    return (np.clip(audio, -1, 1) * 32767).astype(np.int16) if was_int else audio.astype(np.float32)


def _band(x: np.ndarray, sr: int, low: float | None, high: float | None, order: int = 4) -> np.ndarray:
    from scipy.signal import butter, sosfilt

    nyq = sr / 2
    if low and high:
        sos = butter(order, [low / nyq, min(high / nyq, 0.99)], btype="band", output="sos")
    elif low:
        sos = butter(order, low / nyq, btype="high", output="sos")
    else:
        sos = butter(order, min(high / nyq, 0.99), btype="low", output="sos")
    return sosfilt(sos, x).astype(np.float32)


def _delay(x: np.ndarray, samples: int, gain: float) -> np.ndarray:
    out = np.zeros(len(x) + samples, dtype=np.float32)
    out[: len(x)] += x
    out[samples:] += gain * x
    return out


def apply(audio: np.ndarray, sr: int, effect: str) -> np.ndarray:
    effect = (effect or "").strip().lower()
    if not effect or effect not in EFFECTS or audio.size == 0:
        return audio
    x, was_int = _to_float(audio)
    peak = float(np.max(np.abs(x))) or 0.9
    if effect == "radio":
        y = _band(x, sr, 400, 3200)
        y = np.tanh(y * 3.0) / np.tanh(3.0)
        y += np.random.default_rng(0).normal(0, 0.004, len(y)).astype(np.float32)
    elif effect == "reverb":
        y = np.zeros(len(x) + int(sr * 0.35), dtype=np.float32)
        y[: len(x)] = x
        for ms, g in ((23, 0.30), (31, 0.26), (41, 0.22), (59, 0.17), (83, 0.12), (127, 0.08), (181, 0.05)):
            d = int(sr * ms / 1000)
            y[d : d + len(x)] += g * x
        y = _band(y, sr, 120, None, 2)
    elif effect == "jarvis":
        d = int(sr * 0.012)
        y = _delay(x, d, 0.32)
        t = np.arange(len(y), dtype=np.float32) / sr
        ring = 0.12 * y * np.sin(2 * np.pi * 90 * t)  # a light ring-mod shimmer
        y = _band(y + ring, sr, 140, None, 2)
        hi = _band(y, sr, 3000, None, 2)
        y = y + 0.25 * hi
    else:  # helmet
        y = _band(x, sr, None, 2200)
        y = _delay(y, int(sr * 0.004), 0.45)
    return _back(y, was_int, peak)
