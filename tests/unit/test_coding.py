"""Coding tools: local single-file generation and the Claude Code handoff."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from nexus.ai.provider import ToolCall
from nexus.core import process
from nexus.core.orchestrator import Orchestrator
from nexus.security.policy import RiskLevel
from nexus.tools.base import ToolContext
from nexus.tools.builtin import build_registry
from nexus.tools.coding import CodeWithClaude, WriteCode, strip_fences
from tests.helpers import FakeProvider, make_services


def _ctx(s):
    return ToolContext(services=s, cancel=asyncio.Event(), trace_id="t")


def test_strip_fences_handles_wrapped_and_chatty_output():
    assert strip_fences("```python\nprint('hi')\n```") == "print('hi')\n"
    assert strip_fences("Here you go:\n```bash\necho hi\n```\nEnjoy!") == "echo hi\n"
    assert strip_fences("print(1)") == "print(1)\n"


def test_write_code_uses_the_coder_model_and_checks_python(tmp_path):
    code = "```python\n#!/usr/bin/env python3\nprint('renamed')\n```"

    async def go():
        p = FakeProvider([code], models=["qwen3:4b-instruct", "qwen2.5-coder:3b"])
        s = make_services(p, security__allowed_roots=[str(tmp_path)])
        await s.models.refresh()
        tool = WriteCode()
        target = tmp_path / "scripts" / "rename.py"
        args = tool.Args(path=str(target), instructions="rename screenshots by date")
        assert tool.assess(args, s).level == RiskLevel.REVERSIBLE
        r = await tool.run(args, _ctx(s))
        return r, p, target

    r, p, target = asyncio.run(go())
    assert r.ok and "syntax checks out" in r.summary, r.summary
    assert p.calls[0]["model"] == "qwen2.5-coder:3b"
    assert target.read_text() == "#!/usr/bin/env python3\nprint('renamed')\n"
    assert os.access(target, os.X_OK), "scripts with a shebang are made executable"


def test_rewriting_an_existing_file_asks_and_keeps_a_backup(tmp_path):
    target = tmp_path / "tool.py"
    target.write_text("print('old')\n")

    async def go():
        p = FakeProvider(["print('new')"], models=["qwen3:4b-instruct", "qwen2.5-coder:3b"])
        s = make_services(p, security__allowed_roots=[str(tmp_path)])
        await s.models.refresh()
        tool = WriteCode()
        args = tool.Args(path=str(target), instructions="print new instead")
        level = tool.assess(args, s).level
        r = await tool.run(args, _ctx(s))
        return level, r, p

    level, r, p = asyncio.run(go())
    assert level == RiskLevel.SENSITIVE
    assert r.ok and target.read_text() == "print('new')\n"
    assert Path(r.data["backup"]).read_text() == "print('old')\n"
    assert "print('old')" in p.calls[0]["messages"][-1].content, "the current file is given to the model"


def test_write_code_without_the_model_points_to_claude(tmp_path):
    async def go():
        s = make_services(FakeProvider(models=["qwen3:4b-instruct"]), security__allowed_roots=[str(tmp_path)])
        await s.models.refresh()
        return await WriteCode().run(WriteCode.Args(path=str(tmp_path / "a.py"), instructions="do a thing"), _ctx(s))

    r = asyncio.run(go())
    assert not r.ok and "code_with_claude" in r.summary


def test_write_code_refuses_credential_locations():
    s = make_services()
    with pytest.raises(PermissionError):
        WriteCode().assess(WriteCode.Args(path="~/.ssh/config.py", instructions="x y z"), s)


def test_claude_handoff_always_asks_and_opens_a_terminal_in_the_folder(tmp_path, monkeypatch):
    launched = []
    monkeypatch.setattr(process, "spawn_detached", lambda argv, cwd=None: launched.append((argv, cwd)) or 4242)
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    s = make_services(security__allowed_roots=[str(tmp_path)])
    tool = CodeWithClaude()
    assert tool.available(s)[0]
    args = tool.Args(task="build a weather app with a CLI", directory=str(tmp_path / "weather"))
    a = tool.assess(args, s)
    assert a.level == RiskLevel.DESTRUCTIVE and "Anthropic" in a.reason

    r = asyncio.run(tool.run(args, _ctx(s)))
    assert r.ok and r.data["created"] and (tmp_path / "weather").is_dir()
    argv, cwd = launched[0]
    assert argv[:3] == ["kitty", "--directory", str(tmp_path / "weather")]
    assert argv[-2:] == ["/usr/bin/claude", "build a weather app with a CLI"]
    assert not any("dangerously" in a for a in argv), "Claude Code keeps its own permission prompts"


def test_claude_handoff_refuses_secrets_and_the_whole_home(tmp_path, monkeypatch):
    monkeypatch.setattr(process, "spawn_detached", lambda *a, **k: pytest.fail("must not launch"))
    s = make_services()
    tool = CodeWithClaude()
    r = asyncio.run(tool.run(tool.Args(task="deploy with key sk-ant-api03-" + "a" * 40, directory="~/proj"), _ctx(s)))
    assert not r.ok
    r = asyncio.run(tool.run(tool.Args(task="clean up my stuff", directory="~"), _ctx(s)))
    assert not r.ok


def test_claude_handoff_is_never_auto_approved(tmp_path, monkeypatch):
    """Through the real executor: level 3 → the approval prompt; denied → nothing launches."""
    monkeypatch.setattr(process, "spawn_detached", lambda *a, **k: pytest.fail("must not launch"))
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")

    async def go():
        p = FakeProvider([[ToolCall("code_with_claude", {"task": "build an app", "directory": str(tmp_path / "app")})], "Okay, I won't."])
        s = make_services(p, security__allowed_roots=[str(tmp_path)])
        asks = []

        async def deny(e):
            asks.append(e.payload)
            s.approvals.resolve(e.payload["id"], False)

        s.bus.subscribe("tool.approval_required", deny)
        r = await Orchestrator(s, build_registry([])).submit("build me an app with claude in the app folder")
        return r, asks

    r, asks = asyncio.run(go())
    assert asks and r.tools and not r.tools[0]["ok"]


def test_launched_apps_do_not_inherit_the_nexus_mic(monkeypatch):
    monkeypatch.setenv("PULSE_SOURCE", "nexus_aec_source")
    assert "PULSE_SOURCE" not in process.clean_env()
    monkeypatch.setenv("PULSE_SOURCE", "my_usb_mic")
    assert process.clean_env()["PULSE_SOURCE"] == "my_usb_mic"


def test_coding_requests_get_the_coding_tools_not_the_generic_writers():
    from nexus.core.tool_selector import ToolSelector

    reg = build_registry([])
    names = lambda text: {t.name for t in ToolSelector().select(text, reg.all())}
    for request in ("write me a python script that renames my screenshots", "build me a weather app in ~/Projects/weather",
                    "fix the failing tests in ~/NEXUS, use claude", "can you code a function that checks primes"):
        offered = names(request)
        assert {"write_code", "code_with_claude"} <= offered, request
        assert not offered & {"create_file", "edit_file", "make_directory", "list_directory"}, request
    # ordinary file requests keep the file tools
    assert {"create_file", "list_directory"} <= names("create notes.txt on the desktop with my shopping list")


def test_explicit_use_claude_offers_only_claude(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")

    async def go():
        p = FakeProvider(["Sure."])
        s = make_services(p)
        await Orchestrator(s, build_registry([])).submit("fix the failing tests in ~/NEXUS, use claude")
        return p

    p = asyncio.run(go())
    assert [t["function"]["name"] for t in p.calls[0]["tools"]] == ["code_with_claude"]


def test_bash_output_is_syntax_checked(tmp_path):
    async def go():
        p = FakeProvider(["#!/bin/bash\nif [ -d x ; then\necho hi"], models=["qwen3:4b-instruct", "qwen2.5-coder:3b"])
        s = make_services(p, security__allowed_roots=[str(tmp_path)])
        await s.models.refresh()
        return await WriteCode().run(WriteCode.Args(path=str(tmp_path / "b.sh"), instructions="do a thing"), _ctx(s))

    r = asyncio.run(go())
    assert r.ok and "bash syntax error" in r.summary
