"""A local voice that can't load must not leave NEXUS mute."""
import asyncio

import numpy as np

import nexus.voice.tts as T
from nexus.core.config import TTSConfig


class Broken:
    def __init__(self, config):
        self.config = config

    async def load(self):
        raise ImportError("No module named 'huggingface_hub'")


class Works:
    sample_rate = 22050

    def __init__(self, config):
        self.config = config
        self.loaded = False

    @property
    def available(self):
        return True, "ok"

    async def load(self):
        self.loaded = True

    async def synthesize(self, text):
        return np.ones(10, dtype=np.int16)


def test_falls_back_to_next_local_voice(monkeypatch):
    monkeypatch.setattr(T, "KokoroTTS", Works)
    got = asyncio.run(T.load_resilient(Broken(TTSConfig())))
    assert isinstance(got, Works) and got.loaded


def test_raises_when_nothing_loads(monkeypatch):
    monkeypatch.setattr(T, "KokoroTTS", Broken)
    monkeypatch.setattr(T, "PiperTTS", Broken)
    try:
        asyncio.run(T.load_resilient(Broken(TTSConfig())))
    except ImportError:
        return
    raise AssertionError("expected the first error")


def test_elevenlabs_survives_without_local_voice(monkeypatch):
    monkeypatch.setattr(T, "elevenlabs_key", lambda: "test")
    monkeypatch.setattr(T, "KittenTTS", Broken)
    monkeypatch.setattr(T, "KokoroTTS", Broken)
    monkeypatch.setattr(T, "PiperTTS", Broken)
    monkeypatch.setattr(T, "make_tts", lambda cfg: Broken(cfg))
    el = T.ElevenLabsTTS(TTSConfig(engine="elevenlabs", elevenlabs_voice_id="v"))

    async def run():
        await el.load()  # must not raise
        return await el._local("hi")
    assert len(asyncio.run(run())) == 0
