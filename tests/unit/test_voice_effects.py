"""Voice effects keep length/loudness sane, keep the dtype, and do nothing when off."""
from __future__ import annotations

import numpy as np
import pytest

from nexus.voice import effects


@pytest.mark.parametrize("dtype", [np.float32, np.int16])
@pytest.mark.parametrize("name", ["radio", "reverb", "jarvis", "helmet"])
def test_effects(name, dtype):
    sr = 24000
    t = np.arange(sr // 2) / sr
    tone = (0.5 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    audio = (tone * 32767).astype(np.int16) if dtype == np.int16 else tone
    out = effects.apply(audio, sr, name)
    assert out.dtype == audio.dtype and len(out) >= len(audio)
    peak = np.abs(out.astype(np.float32)).max() / (32767 if dtype == np.int16 else 1)
    assert 0.3 < peak <= 0.99
    assert not np.array_equal(out[: len(audio)], audio)


def test_off_or_unknown_is_untouched():
    a = np.ones(10, dtype=np.float32)
    assert effects.apply(a, 24000, "") is a and effects.apply(a, 24000, "chipmunk") is a
