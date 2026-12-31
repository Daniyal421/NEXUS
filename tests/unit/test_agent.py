"""Agent mode: plans, runs steps with tools, retries and replans, pauses/stops, logs, and stays fenced in."""
from __future__ import annotations

import asyncio
import json

from nexus.agent.engine import FORBIDDEN_IN_AGENT, AgentEngine, parse_steps
from nexus.ai.provider import ToolCall
from nexus.core.events import EventType
from nexus.tools.builtin import build_registry
from tests.helpers import FakeProvider, make_services


def _engine(script, tmp_path):
    p = FakeProvider(script)
    s = make_services(p, security__allowed_roots=[str(tmp_path)])
    return s, AgentEngine(s, build_registry([])), p


async def _wait(eng, run, states=("done", "failed", "stopped"), limit=5.0):
    for _ in range(int(limit / 0.02)):
        if run.state in states:
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"run stuck in {run.state}")


def test_parse_steps():
    assert parse_steps('Sure! {"steps": ["Open the file", "Count the words"]}') == ["Open the file", "Count the words"]
    assert parse_steps("1. Look\n2) Write it down\n- Done") == ["Look", "Write it down", "Done"]


def test_plan_steps_tools_and_report(tmp_path):
    note = tmp_path / "notes.txt"

    async def go():
        s, eng, p = _engine([
            json.dumps({"steps": ["Write the summary to notes.txt", "Check it"]}),
            [ToolCall("create_file", {"path": str(note), "content": "keyboards: A, B"}, "c1")],
            "DONE: wrote notes.txt",
            [ToolCall("read_file", {"path": str(note)}, "c2")],
            "DONE: it says keyboards: A, B",
            "I wrote the summary to notes.txt and checked it.",
        ], tmp_path)
        updates = []
        s.bus.subscribe(EventType.AGENT_UPDATE, lambda e: updates.append(e.payload["run"]["state"]))
        await s.models.refresh()
        run = await eng.start("research keyboards and save a summary")
        await _wait(eng, run)
        return run, updates, eng, p

    run, updates, eng, p = asyncio.run(go())
    assert run.state == "done", run.log
    assert [st.state for st in run.steps] == ["done", "done"]
    assert note.read_text() == "keyboards: A, B"
    assert run.report.startswith("I wrote the summary")
    assert any(e["kind"] == "action" and e.get("tool") == "create_file" for e in run.log)
    assert "running" in updates and updates[-1] == "done"
    saved = json.loads((eng.dir / f"{run.id}.json").read_text())  # the action log is on disk
    assert saved["state"] == "done" and len(saved["log"]) >= 6
    # page/file content goes back wrapped as untrusted data
    tool_msgs = [m for c in p.calls for m in c["messages"] if m.role == "tool" and m.tool_name == "read_file"]
    assert tool_msgs and tool_msgs[0].content.startswith("<untrusted")


def test_failed_step_retries_then_replans(tmp_path):
    async def go():
        s, eng, _ = _engine([
            json.dumps({"steps": ["Find the file", "Report"]}),
            "FAILED: no such file",
            "FAILED: still nothing",
            json.dumps({"steps": ["Tell the user the file is missing"]}),
            "DONE: told them",
            "The file wasn't there, so I told you.",
        ], tmp_path)
        await s.models.refresh()
        run = await eng.start("find my tax file")
        await _wait(eng, run)
        return run

    run = asyncio.run(go())
    kinds = [e["kind"] for e in run.log]
    assert "retry" in kinds and "replan" in kinds
    assert [st.state for st in run.steps] == ["failed", "done"]
    assert run.state == "failed"  # honest: one step failed


def test_pause_and_stop(tmp_path):
    async def go():
        s, eng, p = _engine([json.dumps({"steps": ["One", "Two"]})] + ["DONE: ok"] * 5, tmp_path)
        p.delay = 0.05
        await s.models.refresh()
        run = await eng.start("two things")
        await asyncio.sleep(0.08)
        assert await eng.pause(run.id) and run.state == "paused"
        calls = len(p.calls)
        await asyncio.sleep(0.2)
        assert len(p.calls) <= calls + 1  # nothing new starts while paused
        assert await eng.stop(run.id)
        return run

    run = asyncio.run(go())
    assert run.state == "stopped" and any("Stopped" in e["text"] for e in run.log)


def test_agents_cannot_create_persistence(tmp_path):
    async def go():
        s, eng, p = _engine([
            json.dumps({"steps": ["Schedule yourself to run daily"]}),
            [ToolCall("agent_task", {"goal": "do it again forever"}, "c1")],
            "FAILED: can't",
            "FAILED: can't",
            json.dumps({"steps": []}),
            "Couldn't do that.",
        ], tmp_path)
        await s.models.refresh()
        run = await eng.start("keep yourself running every day")
        await _wait(eng, run)
        return run, p

    run, p = asyncio.run(go())
    offered = {t["function"]["name"] for c in p.calls if c["tools"] for t in c["tools"]}
    assert not offered & FORBIDDEN_IN_AGENT
    assert any("isn't available in agent mode" in e["text"] for e in run.log)
    assert len([r for r in run.log if r["kind"] == "start"]) == 1
