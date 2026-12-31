"""nexus --selftest against a scripted daemon: it reads the right messages and reports honestly."""
from __future__ import annotations

import asyncio
import json

from nexus.app import selftest
from tests.unit.test_shell_frontend import short_runtime_dir  # noqa: F401
from nexus.ui.shell_server import socket_path


def _serve(script):
    """A stand-in daemon: answers each command with the scripted messages."""
    async def handle(reader, writer):
        while line := await reader.readline():
            cmd = json.loads(line).get("cmd")
            for msg in script.get(cmd, []):
                writer.write(json.dumps(msg).encode() + b"\n")
                await writer.drain()
    return handle


def _run(script, voice=True) -> int:
    async def go():
        socket_path().parent.mkdir(parents=True, exist_ok=True)
        server = await asyncio.start_unix_server(_serve(script), path=str(socket_path()))
        try:
            return await selftest._run(voice)
        finally:
            server.close()
    return asyncio.run(go())


HELLO = {"t": "hello", "name": "NEXUS", "model": "m", "voice": "sleep", "state": "idle", "health": [{"name": "ollama", "status": "ok"}]}


def test_all_good(short_runtime_dir, capsys):  # noqa: F811
    code = _run({
        "hello": [HELLO],
        "submit": [{"t": "user", "text": "x"}, {"t": "reply", "text": "42"}],
        "selftest": [{"t": "selftest", "ok": True, "seconds": 2, "voice": "Kokoro", "wakeHeard": "Nexus, what's", "wakeOk": True},
                     {"t": "user", "text": "what's the capital of France?"}, {"t": "state", "state": "speaking"},
                     {"t": "reply", "text": "Paris, Sir."}, {"t": "state", "state": "idle"}],
    })
    out = capsys.readouterr().out
    assert code == 0 and "6 of 6 passed" in out


def test_wrong_answers_and_silence_fail(short_runtime_dir, capsys):  # noqa: F811
    code = _run({
        "hello": [HELLO],
        "submit": [{"t": "reply", "text": "41"}],
        "selftest": [{"t": "selftest", "ok": True, "seconds": 2, "voice": "Kokoro", "wakeHeard": "next is", "wakeOk": False},
                     {"t": "user", "text": "what's the capital of France?"}, {"t": "reply", "text": "Lyon."}],
    })
    out = capsys.readouterr().out
    assert code == 1
    assert "typed request" in out.split("FAIL")[1]           # 41 is not 42
    assert "NOTE" in out                                      # the wake word miss is only a note
    assert "never started speaking" in out


def test_daemon_not_running(short_runtime_dir, capsys):  # noqa: F811
    assert asyncio.run(selftest._run(True)) == 1
    assert "not running" in capsys.readouterr().out
