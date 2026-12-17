"""Keeping NEXUS from hearing itself.

Three layers, each enough on its own in easy cases:

1. ``EchoCanceller`` — PipeWire's WebRTC echo canceller in *monitor mode*: the
   sound going to the speakers (NEXUS's voice, but also music or a video) is the
   reference that gets subtracted from the microphone. It is loaded by a
   ``pw-cli -m`` child process, so it exists only while NEXUS listens and goes
   away with it — even after a crash (PR_SET_PDEATHSIG). Default devices are
   not changed and no file is written. Off with ``voice.audio.echo_cancel``.

2. ``EchoGate`` — NEXUS knows exactly what it is playing and when it becomes
   audible. While it speaks (plus a short tail for speaker latency and room
   reverb) a microphone frame only counts as the user if it is clearly louder
   than the echo expected from what is being played; otherwise the speech
   detector is given silence. Talking over it ("Nexus, stop") still works.

3. ``looks_like_echo`` — a transcript made mostly of words NEXUS just said is
   dropped, including a wake word it pronounced itself.
"""

from __future__ import annotations

import asyncio
import ctypes
import difflib
import logging
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np

log = logging.getLogger("nexus.voice.echo")

SOURCE_NODE = "nexus_aec_source"
SINK_NODE = "nexus_aec_sink"
_MODULE_DIRS = ("/usr/lib/pipewire-0.3", "/usr/lib64/pipewire-0.3", "/usr/lib/x86_64-linux-gnu/pipewire-0.3")


# ── 1. PipeWire echo cancellation ────────────────────────────────────────
def _set_pdeathsig() -> None:  # runs in the child before exec
    try:
        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG
    except Exception:
        pass


def _pactl(*args: str) -> str:
    try:
        return subprocess.run(["pactl", *args], capture_output=True, text=True, timeout=3).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def module_available() -> bool:
    return any(Path(d, "libpipewire-module-echo-cancel.so").exists() for d in _MODULE_DIRS)


def module_args(source: str, sink: str) -> str:
    return (
        "{ library.name = aec/libspa-aec-webrtc monitor.mode = true "
        "node.latency = 1024/48000 audio.rate = 48000 audio.channels = 1 audio.position = [ MONO ] "
        "aec.args = { webrtc.gain_control = false webrtc.extended_filter = true "
        "webrtc.delay_agnostic = true webrtc.high_pass_filter = true webrtc.noise_suppression = true } "
        f'capture.props = {{ node.name = nexus_aec_capture node.passive = true target.object = "{source}" }} '
        f'source.props = {{ node.name = {SOURCE_NODE} node.description = "NEXUS echo-cancelled mic" priority.session = 0 }} '
        f'sink.props = {{ node.name = {SINK_NODE} node.description = "NEXUS echo reference" priority.session = 0 }} '
        f'playback.props = {{ node.name = nexus_aec_playback target.object = "{sink}" }} }}'
    )


class EchoCanceller:
    def __init__(self) -> None:
        self._proc: subprocess.Popen | None = None
        self.active = False
        self.detail = ""

    @staticmethod
    def available() -> tuple[bool, str]:
        if not (shutil.which("pw-cli") and shutil.which("pactl")):
            return False, "pw-cli / pactl not found"
        if not module_available():
            return False, "PipeWire echo-cancel module not installed"
        return True, "PipeWire WebRTC echo canceller"

    async def start(self) -> bool:
        ok, why = self.available()
        if not ok:
            self.detail = why
            return False
        source, sink = _pactl("get-default-source"), _pactl("get-default-sink")
        if not source or not sink or SOURCE_NODE in source:
            self.detail = "could not read the default microphone / speakers"
            return False
        if SOURCE_NODE in _pactl("list", "short", "sources"):
            # left over from a NEXUS that was killed hard; reuse it
            self.active, self.detail = True, f"echo cancellation on {source}"
            return True
        self._proc = subprocess.Popen(
            ["pw-cli", "-m", "load-module", "libpipewire-module-echo-cancel", module_args(source, sink)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            preexec_fn=_set_pdeathsig,
        )
        for _ in range(30):
            await asyncio.sleep(0.1)
            if self._proc.poll() is not None:
                err = (self._proc.stderr.read() or b"").decode(errors="replace")[-200:] if self._proc.stderr else ""
                self.detail = f"echo canceller failed to load: {err.strip() or self._proc.returncode}"
                self._proc = None
                return False
            if SOURCE_NODE in _pactl("list", "short", "sources"):
                self.active, self.detail = True, f"echo cancellation on {source}"
                log.info("Echo cancellation active (%s → %s)", source, SOURCE_NODE)
                return True
        self.detail = "echo canceller did not appear"
        await self.stop()
        return False

    async def stop(self) -> None:
        self.active = False
        proc, self._proc = self._proc, None
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                await asyncio.to_thread(proc.wait, 3)
            except subprocess.TimeoutExpired:
                proc.kill()


# ── 2. playback-aware gate ───────────────────────────────────────────────
def _rms(frame: np.ndarray) -> float:
    x = frame.astype(np.float32)
    if frame.dtype == np.int16:
        x /= 32768.0
    return float(np.sqrt(np.mean(x * x))) if x.size else 0.0


class PlaybackTrace:
    """What the speaker is playing, stamped with when it becomes audible.

    Written from the playback thread, read from the asyncio loop."""

    def __init__(self, keep_seconds: float = 8.0) -> None:
        self._blocks: deque[tuple[float, float]] = deque()
        self._lock = threading.Lock()
        self._keep = keep_seconds
        self.last_audible = 0.0

    def played(self, block: np.ndarray, sample_rate: int, output_latency: float) -> None:
        now = time.monotonic()
        audible_at = now + max(0.0, output_latency)
        end = audible_at + len(block) / sample_rate
        with self._lock:
            self._blocks.append((audible_at, _rms(block)))
            self.last_audible = max(self.last_audible, end)
            while self._blocks and self._blocks[0][0] < now - self._keep:
                self._blocks.popleft()

    def stopped(self) -> None:
        """Interrupted: nothing more will come out after what is already buffered."""
        with self._lock:
            self.last_audible = min(self.last_audible, time.monotonic() + 0.15)

    def level(self, start: float, end: float) -> float:
        with self._lock:
            return max((r for t, r in self._blocks if start <= t <= end), default=0.0)


class EchoGate:
    """Decides whether a microphone frame may be the user while NEXUS talks."""

    def __init__(self, trace: PlaybackTrace, *, margin: float = 2.5, tail: float = 0.6,
                 window: tuple[float, float] = (0.45, 0.1), initial_coupling: float = 1.0) -> None:
        self.trace = trace
        self.margin = margin            # user must be this many times louder than the expected echo (2.5 ≈ 8 dB)
        self.tail = tail                # reverb + latency slack after the last audible block
        self.window = window            # how far back / ahead to look for the playing block
        self._ratios: deque[float] = deque(maxlen=400)
        self._initial = initial_coupling
        self.blocked = 0
        self.passed = 0

    @property
    def coupling(self) -> float:
        """Mic level per unit of playback level (how loud our own echo is), learned while speaking."""
        if len(self._ratios) < 12:
            return self._initial
        # The loud end of our own echo is what the user has to beat; the user
        # talking over NEXUS is rare enough not to move the 90th percentile.
        return float(np.percentile(np.asarray(self._ratios), 90))

    def in_echo_zone(self, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        return now <= self.trace.last_audible + self.tail

    def admit(self, frame: np.ndarray, now: float | None = None) -> bool:
        """True if the frame should reach the speech detector unchanged."""
        now = time.monotonic() if now is None else now
        if not self.in_echo_zone(now):
            return True
        mic = _rms(frame)
        ref = self.trace.level(now - self.window[0], now + self.window[1])
        if ref <= 1e-4:
            # in the tail: what the speaker last played, decaying
            ref = self.trace.level(now - self.window[0] - self.tail, now) * 0.5
        if ref > 1e-4:
            self._ratios.append(mic / ref)
        expected = self.coupling * ref
        if mic > max(expected * self.margin, 0.01):
            self.passed += 1
            return True
        self.blocked += 1
        return False


# ── 3. transcript check ──────────────────────────────────────────────────
_WORD = re.compile(r"[a-z0-9']+")


def _words(text: str) -> list[str]:
    return _WORD.findall(text.casefold())


def looks_like_echo(transcript: str, recent_speech: list[str], *, overlapped_playback: bool) -> bool:
    """Mostly words NEXUS just said (whisper rarely reproduces punctuation or exact spelling).

    Only speech that overlapped NEXUS's own playback (incl. speaker latency and
    a reverb tail) can be echo. Anything said after it went quiet is the user,
    even if it repeats its words — "Yes" to "Yes or no?", or "open YouTube in a
    new tab" right after "I opened YouTube in a new tab".
    """
    heard = _words(transcript)
    if not heard or not recent_speech or not overlapped_playback:
        return False
    said = _words(" ".join(recent_speech))
    if not said:
        return False
    # Compare with every stretch of what NEXUS said of about the same length:
    # an echo reads like one of them (whisper garbles a little), while a new
    # request that merely reuses some words ("close the YouTube tab") does not.
    heard_text = " ".join(heard)
    best = 0.0
    for n in {max(1, len(heard) - 1), len(heard), len(heard) + 1}:
        for i in range(0, max(1, len(said) - n + 1)):
            best = max(best, difflib.SequenceMatcher(None, heard_text, " ".join(said[i:i + n])).ratio())
            if best >= 0.999:
                return True
    return best >= 0.8
