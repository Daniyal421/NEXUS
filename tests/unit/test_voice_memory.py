"""Memory savers in the voice stack: one shared Kokoro model, and recycling a bloated Phonon."""

from __future__ import annotations

import asyncio
import dataclasses
import sys
import types

import numpy as np

from nexus.core.config import STTConfig, TTSConfig
from nexus.voice import stt as stt_mod
from nexus.voice import tts as tts_mod


def test_kokoro_model_is_loaded_once_per_process(monkeypatch, tmp_path):
    made = []

    class FakeKokoro:
        @classmethod
        def from_session(cls, session, voices):
            made.append(voices)
            return cls()

    ort = types.SimpleNamespace(SessionOptions=lambda: types.SimpleNamespace(), InferenceSession=lambda *a, **k: object())
    monkeypatch.setitem(sys.modules, "onnxruntime", ort)
    monkeypatch.setitem(sys.modules, "kokoro_onnx", types.SimpleNamespace(Kokoro=FakeKokoro))
    monkeypatch.setattr(tts_mod, "_KOKORO", {})
    cfg = TTSConfig(kokoro_model=str(tmp_path / "m.onnx"), kokoro_voices=str(tmp_path / "v.bin"))
    a, b = tts_mod.KokoroTTS(cfg), tts_mod.KokoroTTS(dataclasses.replace(cfg, kokoro_voice="af_heart"))
    asyncio.run(a.load())
    asyncio.run(b.load())
    assert a._k is b._k and len(made) == 1
    other = tts_mod.KokoroTTS(TTSConfig(kokoro_model=str(tmp_path / "other.onnx"), kokoro_voices=cfg.kokoro_voices))
    asyncio.run(other.load())
    assert other._k is not a._k and len(made) == 2


def test_phonon_restarts_when_bloated_and_idle(monkeypatch):
    async def go():
        p = stt_mod.PhononSTT(STTConfig())
        p.RECYCLE_IDLE_S = 0.05
        restarts = []
        mb = {"v": 1500}
        p._server_mb = lambda: mb["v"]  # type: ignore[method-assign]

        async def restart():
            restarts.append(1)
            mb["v"] = 950

        p._restart = restart  # type: ignore[method-assign]
        p._ready, p._client = True, object()

        async def post(wav, prompt):
            return "hello"

        p._post = post  # type: ignore[method-assign]
        audio = np.zeros(16000, dtype=np.int16)
        assert await p.transcribe(audio) == "hello"
        assert await p.transcribe(audio) == "hello"  # still busy: one restart queued, not two
        await asyncio.sleep(0.3)
        assert restarts == [1] and p._recycling is None
        assert await p.transcribe(audio) == "hello"  # now small: nothing queued
        assert p._recycling is None

    asyncio.run(go())


def test_phonon_small_server_is_left_alone():
    p = stt_mod.PhononSTT(STTConfig())
    p._server_mb = lambda: 900  # type: ignore[method-assign]
    p._maybe_recycle()
    assert p._recycling is None
