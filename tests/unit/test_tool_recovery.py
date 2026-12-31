"""When a tool call fails, the model gets what it needs to recover instead of failing the same way."""
from __future__ import annotations

import asyncio

from nexus.ai.provider import ToolCall
from nexus.core.orchestrator import Orchestrator, _call_key
from nexus.tools.builtin import build_registry
from nexus.tools.filesystem import missing
from tests.helpers import FakeProvider, make_services


def test_missing_file_suggests_what_is_there(tmp_path):
    (tmp_path / "build.sh").write_text("x")
    (tmp_path / "README.md").write_text("x")
    (tmp_path / "src").mkdir()
    # a near miss names the likely file
    assert "Did you mean: build.sh" in missing(tmp_path / "biuld.sh")
    # nothing close: what's actually in the folder
    msg = missing(tmp_path / "project_architecture.md")
    assert "Recent items" in msg and "README.md" in msg and "src/" in msg
    # a folder that doesn't exist: the nearest one that does, and what's in it
    msg = missing(tmp_path / "nope" / "x.txt")
    assert "doesn't exist" in msg and "build.sh" in msg


def test_identical_failing_call_is_not_run_twice(tmp_path):
    ghost = str(tmp_path / "ghost.txt")
    call = lambda: [ToolCall("read_file", {"path": ghost})]

    async def go():
        p = FakeProvider([call(), call(), "I couldn't find that file."])
        s = make_services(p)
        o = Orchestrator(s, build_registry([]))
        ran = []
        real = o.executor.execute

        async def counting(c, ctx, **kw):
            ran.append(c.name)
            return await real(c, ctx, **kw)
        o.executor.execute = counting
        await o.submit("read ghost.txt for me")
        return p, ran

    p, ran = asyncio.run(go())
    assert ran == ["read_file"], "the repeat was answered without running the tool again"
    tool_msgs = [m.content for m in p.calls[-1]["messages"] if m.role == "tool"]
    assert len(tool_msgs) == 2 and "You already ran exactly this" in tool_msgs[1]


def test_call_key_ignores_argument_order():
    assert _call_key("x", {"a": 1, "b": 2}) == _call_key("x", {"b": 2, "a": 1})
    assert _call_key("x", {"a": 1}) != _call_key("y", {"a": 1})
