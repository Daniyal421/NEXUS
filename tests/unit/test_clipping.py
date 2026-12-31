"""Clipping: start asks, save signals the recorder and returns the new file, nothing without it."""
from __future__ import annotations

import asyncio
import signal

from nexus.security.policy import RiskLevel
from nexus.tools import clipping as K
from tests.helpers import FakeProvider, make_services


def test_save_signals_and_finds_the_new_clip(tmp_path, monkeypatch):
    monkeypatch.setattr(K, "CLIP_DIR", tmp_path)

    class Proc:
        returncode = None
        sent = []

        def send_signal(self, sig):
            self.sent.append(sig)
            if sig == signal.SIGUSR1:
                (tmp_path / "Replay_1.mp4").write_bytes(b"x")

    c = K.Clipper()
    c.proc = Proc()
    path = asyncio.run(c.save())
    assert path == tmp_path / "Replay_1.mp4" and Proc.sent == [signal.SIGUSR1]


def test_start_asks_and_save_without_buffer_explains():
    s = make_services(FakeProvider([]))
    tool = K.Clip()
    assert tool.assess(tool.Args(action="start"), s).level == RiskLevel.SENSITIVE
    from nexus.tools.base import ToolContext

    res = asyncio.run(tool.run(tool.Args(action="save"), ToolContext(services=s)))
    assert not res.ok and "start clipping" in res.summary
