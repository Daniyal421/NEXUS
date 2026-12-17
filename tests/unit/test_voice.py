import numpy as np
import pytest

from nexus.voice.tts import SentenceBuffer, speakable
from nexus.voice.vad import EnergyVAD, Segmenter
from nexus.voice.wake_word import KeywordMatcher
from nexus.voice.audio_io import FRAME, rms_level
from nexus.voice.stt import clean_transcript

M = KeywordMatcher("nexus", ["nexis", "next us", "lexus"])


@pytest.mark.parametrize(
    "text, detected, remainder",
    [
        ("NEXUS.", True, ""),
        ("Nexus, open Firefox.", True, "open Firefox"),
        ("Hey Nexus what time is it?", True, "what time is it"),
        ("next us, list my windows", True, "list my windows"),
        ("Lexus.", True, ""),
        ("I was reading about nexus earlier", False, ""),
        ("open firefox", False, ""),
        ("", False, ""),
    ],
)
def test_keyword_matcher(text, detected, remainder):
    m = M.match(text)
    assert m.detected is detected
    if detected:
        assert m.remainder == remainder


def test_sentence_buffer_streams_complete_sentences():
    b = SentenceBuffer()
    out = []
    for piece in ["Opening your ", "development directory. Done", ", it's open! And", " one more"]:
        out += b.push(piece)
    assert out == ["Opening your development directory.", "Done, it's open!"]
    assert b.flush() == "And one more"


def test_speakable_strips_markup():
    assert speakable("**Done.** See `~/NEXUS` at https://x.y/z\n- item") == "Done. See home slash NEXUS at a link item"


def test_segmenter_bounds_and_segments():
    rng = np.random.default_rng(0)
    seg = Segmenter(EnergyVAD(), sensitivity=0.5, end_silence=0.4, max_seconds=2.0)
    silence = lambda: (rng.normal(0, 30, FRAME)).astype(np.int16)
    speech = lambda: (rng.normal(0, 6000, FRAME)).astype(np.int16)
    for _ in range(40):
        assert seg.feed(silence()) is None
    outs = [seg.feed(speech()) for _ in range(10)] + [seg.feed(silence()) for _ in range(8)]
    out = next((o for o in outs if o is not None), None)
    assert out is not None and 0.8 < len(out) / 16000 < 2.0
    # continuous speech is cut at max_seconds — buffers never grow unbounded
    cuts = [seg.feed(speech()) for _ in range(60)]
    cut = next((c for c in cuts if c is not None), None)
    assert cut is not None and len(cut) / 16000 <= 2.0 + 0.1


def test_levels_and_transcript_cleaning():
    assert rms_level(np.zeros(FRAME, np.int16)) == 0.0
    assert rms_level((np.ones(FRAME) * 20000).astype(np.int16)) > 0.8
    assert clean_transcript(" [BLANK_AUDIO] ") == ""
    assert clean_transcript("Open  Firefox.") == "Open Firefox."
