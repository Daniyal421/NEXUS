"""run_python: really sandboxed (no home, no network), outputs come back, runaway code is stopped."""
from __future__ import annotations

import asyncio

import pytest

from nexus.tools.sandbox import build_command, run_sandboxed, sandbox_kind

needs_sandbox = pytest.mark.skipif(sandbox_kind() is None, reason="no bubblewrap/sandbox-exec")


@needs_sandbox
def test_sandbox_blocks_home_and_network_and_returns_files(tmp_path):
    data = tmp_path / "data.csv"
    data.write_text("a,b\n1,2\n")
    code = (
        "import os, socket\n"
        "print('home-visible' if os.path.isdir('/home') and os.listdir('/home') else 'home-hidden')\n"
        "try:\n    socket.create_connection(('1.1.1.1', 80), timeout=2); print('net-open')\n"
        "except OSError:\n    print('net-blocked')\n"
        "print(open('/work/in/data.csv').read().split()[1])\n"
        "open('answer.txt', 'w').write('42')\n"
    )
    res = asyncio.run(run_sandboxed(code, [data], keep_outputs_in=tmp_path / "out"))
    assert res["exit"] == 0, (res["returncode"], res["stderr"], res.get("stdout"))
    assert res["stdout"].split() == ["home-hidden", "net-blocked", "1,2"]
    assert (tmp_path / "out" / "answer.txt").read_text() == "42"


@needs_sandbox
def test_runaway_script_is_stopped():
    res = asyncio.run(run_sandboxed("while True: pass", timeout=1.5))
    assert res["timed_out"] or res["exit"] != 0


def test_bwrap_command_shares_nothing(tmp_path):
    cmd = build_command("bwrap", tmp_path, "/usr/bin/python3")
    assert "--unshare-all" in cmd and "--die-with-parent" in cmd
    binds = [cmd[i + 1] for i, a in enumerate(cmd) if a in ("--bind", "--ro-bind")]
    assert not any(b.startswith("/home") and not b.startswith(str(tmp_path)) for b in binds)
