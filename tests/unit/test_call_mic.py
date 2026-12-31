"""Call microphone: builds sink → loopback → mic, feeds NEXUS's speech, and removes everything."""
from __future__ import annotations

import numpy as np

from nexus.voice import call_mic as C


def test_modules_load_feed_and_unload(monkeypatch):
    calls, loaded = [], iter(["31", "32", "33"])

    def pactl(*args):
        calls.append(args)
        return next(loaded) if args[0] == "load-module" else ""

    class Proc:
        def __init__(self, cmd, **kw):
            self.cmd, self.data = cmd, b""
            self.stdin = self

        def poll(self):
            return None

        def write(self, b):
            self.data += b

        def flush(self):
            pass

        def close(self):
            pass

        def terminate(self):
            pass

    procs = []
    monkeypatch.setattr(C, "_pactl", pactl)
    monkeypatch.setattr(C.shutil, "which", lambda n: "/usr/bin/" + n)
    monkeypatch.setattr(C.subprocess, "Popen", lambda cmd, **kw: procs.append(Proc(cmd)) or procs[-1])
    mic = C.CallMic()
    mic.start()
    assert [c[1] for c in calls] == ["module-null-sink", "module-loopback", "module-remap-source"]
    mic.feed(np.zeros(960, dtype=np.float32), 24000)
    mic.feed(np.zeros(960, dtype=np.float32), 24000)
    assert len(procs) == 1 and "--target" in procs[0].cmd and len(procs[0].data) == 2 * 960 * 4
    mic.stop()
    assert [c for c in calls if c[0] == "unload-module"] == [("unload-module", "33"), ("unload-module", "32"), ("unload-module", "31")]
    assert not mic.on


def test_failed_start_cleans_up(monkeypatch):
    calls = []

    def pactl(*args):
        calls.append(args)
        if args[1] == "module-loopback":
            raise RuntimeError("no default source")
        return "40" if args[0] == "load-module" else ""

    monkeypatch.setattr(C, "_pactl", pactl)
    mic = C.CallMic()
    try:
        mic.start()
    except RuntimeError:
        pass
    assert calls[-1] == ("unload-module", "40") and not mic.on
