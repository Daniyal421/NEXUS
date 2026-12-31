"""NEXUS in your calls: a virtual microphone carrying your voice *and* NEXUS's.

Turning it on (PipeWire/PulseAudio) creates, for this session only:
  - a hidden mixing sink ``nexus_call``,
  - a loopback from your real microphone into it,
  - a microphone ``NEXUS Mic (you + NEXUS)`` made from the mix; pick it in Discord, Zoom, Meet…
NEXUS's speech is fed into the mix as it plays. Turning it off (or quitting NEXUS) removes all
three; nothing is written to your audio configuration.
"""
from __future__ import annotations

import logging
import shutil
import subprocess
import threading

import numpy as np

log = logging.getLogger("nexus.callmic")
MIC_NAME = "NEXUS Mic (you + NEXUS)"


def _pactl(*args: str) -> str:
    r = subprocess.run(["pactl", *args], capture_output=True, text=True, timeout=10)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or f"pactl {args[0]} failed")
    return r.stdout.strip()


class CallMic:
    def __init__(self) -> None:
        self.modules: list[str] = []
        self._feeds: dict[int, subprocess.Popen] = {}
        self._lock = threading.Lock()

    @staticmethod
    def available() -> tuple[bool, str]:
        if not shutil.which("pactl"):
            return False, "needs PipeWire/PulseAudio (pactl)"
        if not shutil.which("pw-cat") and not shutil.which("pacat"):
            return False, "needs pw-cat (pipewire) or pacat"
        return True, ""

    @property
    def on(self) -> bool:
        return bool(self.modules)

    def start(self) -> None:
        if self.on:
            return
        try:
            self.modules.append(_pactl("load-module", "module-null-sink", "sink_name=nexus_call",
                                       "sink_properties=device.description=NEXUS-call-mix"))
            self.modules.append(_pactl("load-module", "module-loopback", "source=@DEFAULT_SOURCE@", "sink=nexus_call",
                                       "latency_msec=30", "source_dont_move=true"))
            self.modules.append(_pactl("load-module", "module-remap-source", "master=nexus_call.monitor",
                                       "source_name=nexus_mic", f"source_properties=device.description=\"{MIC_NAME}\""))
        except Exception:
            self.stop()
            raise

    def feed(self, piece: np.ndarray, rate: int) -> None:
        """Called from the audio thread with float32 mono blocks as they play."""
        if not self.on:
            return
        with self._lock:
            proc = self._feeds.get(rate)
            if proc is None or proc.poll() is not None:
                if shutil.which("pw-cat"):
                    cmd = ["pw-cat", "--playback", "--target", "nexus_call", "--rate", str(rate), "--channels", "1",
                           "--format", "f32", "--latency", "40ms", "-"]
                else:
                    cmd = ["pacat", "--playback", "--device=nexus_call", f"--rate={rate}", "--channels=1",
                           "--format=float32le", "--latency-msec=40"]
                proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self._feeds[rate] = proc
        try:
            proc.stdin.write(np.ascontiguousarray(piece, dtype=np.float32).tobytes())  # type: ignore[union-attr]
            proc.stdin.flush()  # type: ignore[union-attr]
        except (BrokenPipeError, OSError):
            pass

    def stop(self) -> None:
        with self._lock:
            for proc in self._feeds.values():
                try:
                    proc.stdin.close()  # type: ignore[union-attr]
                    proc.terminate()
                except Exception:
                    pass
            self._feeds.clear()
        for mod in reversed(self.modules):
            try:
                _pactl("unload-module", mod)
            except Exception as exc:
                log.warning("Couldn't remove audio module %s: %s", mod, exc)
        self.modules.clear()
