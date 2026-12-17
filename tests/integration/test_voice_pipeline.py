"""Real Piper → resample → Silero VAD → whisper.cpp → wake matcher (no microphone)."""

import asyncio

import numpy as np
import pytest

from nexus.core.config import load_config
from nexus.voice.audio_io import FRAME
from nexus.voice.stt import WhisperSTT
from nexus.voice.tts import PiperTTS
from nexus.voice.vad import Segmenter, make_vad
from nexus.voice.wake_word import KeywordMatcher

cfg = load_config()
_tts = PiperTTS(cfg.voice.tts)
_stt = WhisperSTT(cfg.voice.stt)
pytestmark = pytest.mark.skipif(not (_tts.available[0] and _stt.available), reason="Piper voice or whisper.cpp missing")


def _to_16k(audio: np.ndarray, rate: int) -> np.ndarray:
    x = np.arange(0, len(audio), rate / 16000)
    return np.interp(x, np.arange(len(audio)), audio.astype(np.float32)).astype(np.int16)


def test_spoken_wake_word_and_command_end_to_end():
    async def go():
        speech = await _tts.synthesize("Nexus, open the file manager.")
        audio = _to_16k(speech, _tts.sample_rate)
        silence = np.zeros(16000, np.int16)
        stream = np.concatenate([silence, audio, silence])
        seg = Segmenter(make_vad(), sensitivity=0.5, end_silence=0.6)
        utterances = [u for i in range(0, len(stream) - FRAME, FRAME) if (u := seg.feed(stream[i:i + FRAME])) is not None]
        await _stt.start()
        try:
            text = await _stt.transcribe(utterances[0], prompt="Nexus.")
        finally:
            await _stt.stop()
        return utterances, text

    utterances, text = asyncio.run(go())
    assert len(utterances) == 1
    match = KeywordMatcher(cfg.voice.wakeword.keyword, cfg.voice.wakeword.aliases).match(text)
    assert match.detected, text
    assert "file manager" in match.remainder.lower(), text
