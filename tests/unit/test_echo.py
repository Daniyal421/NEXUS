"""NEXUS must not hear itself (voice/echo.py)."""

from __future__ import annotations

import numpy as np

from nexus.voice import echo
from nexus.voice.echo import EchoCanceller, EchoGate, PlaybackTrace, looks_like_echo, module_args

RATE = 16000


def tone(level: float, seconds: float = 0.08) -> np.ndarray:
    t = np.arange(int(RATE * seconds)) / RATE
    return (np.sin(2 * np.pi * 220 * t) * level * 32767 * np.sqrt(2)).astype(np.int16)


def play(trace: PlaybackTrace, level: float, seconds: float, start: float) -> None:
    """Pretend the speaker played `seconds` of audio at `level`, audible from `start`."""
    block = tone(level, 0.04)
    n = int(seconds / 0.04)
    for i in range(n):
        trace._blocks.append((start + i * 0.04, float(np.sqrt(np.mean((block / 32768.0) ** 2)))))
    trace.last_audible = start + n * 0.04


def test_gate_blocks_own_voice_but_lets_a_louder_user_through():
    trace = PlaybackTrace()
    gate = EchoGate(trace)
    t0 = 1000.0
    play(trace, 0.3, 6.0, t0)
    # echo at the mic is about 0.5× what is played; learn it over the first seconds
    blocked = [gate.admit(tone(0.15), t0 + 0.08 * i) for i in range(40)]
    assert not any(blocked[12:]), "own echo must be blocked once the coupling is learned"
    assert 0.3 < gate.coupling < 0.8
    # the user talking over it, clearly louder than the echo
    assert gate.admit(tone(0.9), t0 + 4.0)
    # quiet user speech under loud playback can't be told apart — blocked
    assert not gate.admit(tone(0.2), t0 + 4.1)


def test_gate_tail_and_quiet_after_playback():
    trace = PlaybackTrace()
    gate = EchoGate(trace, tail=0.6)
    play(trace, 0.3, 1.0, 50.0)
    end = trace.last_audible
    assert gate.in_echo_zone(end + 0.3)
    assert not gate.admit(tone(0.1), end + 0.3), "reverb right after speaking is still echo"
    assert not gate.in_echo_zone(end + 0.7)
    assert gate.admit(tone(0.01), end + 0.7), "after the tail everything passes again"


def test_interrupt_shortens_the_echo_zone():
    trace = PlaybackTrace()
    play(trace, 0.3, 10.0, __import__("time").monotonic())
    trace.stopped()
    assert trace.last_audible <= __import__("time").monotonic() + 0.2


def test_transcript_echo_check():
    said = ["Sure. I opened YouTube in a new tab and started the lofi playlist you like.",
            "If you need anything else, just say Nexus."]
    # garbled fragments of what it said
    assert looks_like_echo("opened YouTube in a new tab", said, overlapped_playback=True)
    assert looks_like_echo("just say, Nexus!", said, overlapped_playback=True)
    assert looks_like_echo("the lofi playlist you like", said, overlapped_playback=True)
    # once NEXUS is quiet, everything is the user, even if it repeats NEXUS's words
    assert not looks_like_echo("the lofi playlist you like", said, overlapped_playback=False)
    assert not looks_like_echo("open YouTube in a new tab", said, overlapped_playback=False)
    # the user's own requests
    assert not looks_like_echo("close the YouTube tab", said, overlapped_playback=True)
    assert not looks_like_echo("what's the weather tomorrow", said, overlapped_playback=False)
    # "Yes or no?" → the user's "yes" must never be dropped once NEXUS has stopped talking
    asked = ["I need your OK for this: sends the email. Yes or no?"]
    assert not looks_like_echo("Yes.", asked, overlapped_playback=False)
    assert not looks_like_echo("no", asked, overlapped_playback=False)
    assert looks_like_echo("yes or no", asked, overlapped_playback=True)
    assert not looks_like_echo("", said, overlapped_playback=True)
    assert not looks_like_echo("anything", [], overlapped_playback=True)


def test_echo_canceller_config_is_safe():
    args = module_args("alsa_input.x", "alsa_output.y")
    # never touches the real mic's volume, never becomes a default device, follows playback (monitor mode)
    assert "webrtc.gain_control = false" in args
    assert "monitor.mode = true" in args
    assert args.count("priority.session = 0") == 2
    assert 'target.object = "alsa_input.x"' in args and 'target.object = "alsa_output.y"' in args


def test_echo_canceller_reports_missing_tools(monkeypatch):
    import asyncio

    monkeypatch.setattr(echo.shutil, "which", lambda name: None)
    ok, why = EchoCanceller.available()
    assert not ok and "pw-cli" in why
    c = EchoCanceller()
    assert asyncio.run(c.start()) is False and not c.active and c.detail
