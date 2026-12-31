"""Microphone capture and speaker playback.

Capture runs in PortAudio's callback thread and hands fixed 80 ms int16 frames
to the asyncio loop through a *bounded* queue (old frames are dropped, never
accumulated). Playback runs in its own thread, is interruptible within one
block (~40 ms), and reports its real output level for the visualiser.
"""

from __future__ import annotations

import asyncio
import logging
import queue
import threading
import time
from collections.abc import Callable

import numpy as np

log = logging.getLogger("nexus.voice.audio")


def drop_realtime() -> int:
    """Switch any real-time thread in this process back to normal scheduling.

    With rtkit installed, PipeWire's client library makes its audio thread real-time, and
    the kernel SIGKILLs a process whose real-time thread stays busy for more than ~0.2 s
    (RLIMIT_RTTIME). That silently killed NEXUS. NEXUS doesn't need real-time audio (the
    PipeWire server has it), and lowering your own priority is always allowed."""
    import os

    dropped = 0
    try:
        tids = os.listdir("/proc/self/task")
    except OSError:
        return 0
    for tid in tids:
        try:
            t = int(tid)
            if os.sched_getscheduler(t) & ~getattr(os, "SCHED_RESET_ON_FORK", 0) in (os.SCHED_FIFO, os.SCHED_RR):
                # rtkit sets reset-on-fork, which an unprivileged process may not clear: keep it
                os.sched_setscheduler(t, os.SCHED_OTHER | getattr(os, "SCHED_RESET_ON_FORK", 0), os.sched_param(0))
                dropped += 1
        except (OSError, ValueError, AttributeError):
            continue
    return dropped


_guard_started = False


def start_realtime_guard(interval: float = 2.0) -> None:
    """Keep this process free of real-time threads (new audio streams add new ones)."""
    global _guard_started
    if _guard_started:
        return
    _guard_started = True

    def run() -> None:
        first = True
        while True:
            n = drop_realtime()
            if n and first:
                log.info("Real-time audio thread switched to normal scheduling (rtkit would kill NEXUS otherwise)")
                first = False
            time.sleep(interval)

    threading.Thread(target=run, name="nexus-rt-guard", daemon=True).start()

SAMPLE_RATE = 16000
FRAME = 1280  # 80 ms at 16 kHz — openWakeWord's native frame size


def rms_level(frame: np.ndarray) -> float:
    """0..1 loudness suitable for a visualiser (log-scaled RMS)."""
    if frame.size == 0:
        return 0.0
    x = frame.astype(np.float32)
    if frame.dtype == np.int16:
        x /= 32768.0
    rms = float(np.sqrt(np.mean(x * x)) + 1e-9)
    db = 20 * np.log10(rms)
    return float(np.clip((db + 60) / 50, 0.0, 1.0))


def resolve_device(name: str, kind: str) -> int | str | None:
    if not name:
        return None
    import sounddevice as sd

    if name.isdigit():
        return int(name)
    key = "max_input_channels" if kind == "input" else "max_output_channels"
    for i, d in enumerate(sd.query_devices()):
        if d[key] > 0 and name.casefold() in d["name"].casefold():
            return i
    log.warning("Audio device %r not found; using default", name)
    return None


def list_devices() -> dict[str, list[str]]:
    import sounddevice as sd

    devices = sd.query_devices()
    return {
        "input": [d["name"] for d in devices if d["max_input_channels"] > 0],
        "output": [d["name"] for d in devices if d["max_output_channels"] > 0],
    }


class AudioCapture:
    def __init__(self, device: str = "", *, max_queue_seconds: float = 3.0) -> None:
        self.device = device
        self.queue: asyncio.Queue[np.ndarray] = asyncio.Queue(maxsize=int(max_queue_seconds * SAMPLE_RATE / FRAME))
        self.level = 0.0
        self.dropped = 0
        self._stream = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def _push(self, frame: np.ndarray) -> None:
        if self.queue.full():
            try:
                self.queue.get_nowait()
                self.dropped += 1
            except asyncio.QueueEmpty:
                pass
        self.queue.put_nowait(frame)

    def _callback(self, indata, frames, time_info, status) -> None:  # PortAudio thread
        if status and status.input_overflow:
            self.dropped += 1
        frame = indata[:, 0].copy()
        self.level = rms_level(frame)
        if self._loop and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._push, frame)

    async def start(self) -> None:
        import sounddevice as sd

        self._loop = asyncio.get_running_loop()
        self._stream = sd.InputStream(
            samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=FRAME,
            device=resolve_device(self.device, "input"), callback=self._callback,
        )
        self._stream.start()
        drop_realtime()
        start_realtime_guard()
        log.info("Microphone capture started")

    async def read(self) -> np.ndarray:
        return await self.queue.get()

    def drain(self) -> None:
        while not self.queue.empty():
            self.queue.get_nowait()

    async def stop(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            finally:
                self._stream = None


class AudioPlayer:
    """Plays queued int16 mono chunks; ``interrupt()`` stops within one block."""

    def __init__(self, device: str = "", on_level: Callable[[float], None] | None = None, trace=None) -> None:
        self.device = device
        self.on_level = on_level
        self.trace = trace  # echo.PlaybackTrace: what is audible when, for the echo gate
        self._queue: queue.Queue[tuple[np.ndarray, int] | None] = queue.Queue(maxsize=64)
        self._interrupt = threading.Event()
        self._idle = threading.Event()
        self._idle.set()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.volume = 1.0
        self.mirror: Callable[[np.ndarray, int], None] | None = None  # also feed the call microphone

    @property
    def playing(self) -> bool:
        return not self._idle.is_set()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="nexus-audio-out", daemon=True)
        self._thread.start()

    def enqueue(self, audio: np.ndarray, sample_rate: int) -> None:
        self._interrupt.clear()
        self._idle.clear()
        self._queue.put((audio, sample_rate))

    def end_of_utterance(self) -> None:
        self._queue.put(None)

    def interrupt(self) -> None:
        self._interrupt.set()
        if self.trace is not None:
            self.trace.stopped()
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
        self._queue.put(None)

    async def wait_idle(self, timeout: float | None = None) -> bool:
        return await asyncio.to_thread(self._idle.wait, timeout)

    def _run(self) -> None:
        import sounddevice as sd

        stream = None
        rate = None
        try:
            while not self._stop.is_set():
                item = self._queue.get()
                if item is None:
                    self._idle.set()
                    if self.on_level:
                        self.on_level(0.0)
                    continue
                audio, sample_rate = item
                if self._interrupt.is_set():
                    continue
                if stream is None or rate != sample_rate:
                    if stream is not None:
                        stream.close()
                    stream = sd.OutputStream(samplerate=sample_rate, channels=1, dtype="float32",
                                             device=resolve_device(self.device, "output"))
                    stream.start()
                    rate = sample_rate
                data = np.clip(audio.astype(np.float32) / 32768.0 * self.volume, -1, 1)
                block = int(sample_rate * 0.04)
                for i in range(0, len(data), block):
                    if self._interrupt.is_set() or self._stop.is_set():
                        break
                    piece = data[i : i + block]
                    stream.write(piece.reshape(-1, 1))
                    if self.mirror is not None:
                        try:
                            self.mirror(piece, sample_rate)
                        except Exception:
                            log.debug("call-mic feed failed", exc_info=True)
                    if self.trace is not None:
                        self.trace.played(piece, sample_rate, float(getattr(stream, "latency", 0.0) or 0.0))
                    if self.on_level:
                        self.on_level(rms_level(piece))
        except Exception:
            log.exception("Audio playback thread failed")
        finally:
            self._idle.set()
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass

    def close(self) -> None:
        self._stop.set()
        self.interrupt()
        if self._thread:
            self._thread.join(timeout=2)
