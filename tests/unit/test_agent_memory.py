import asyncio
from datetime import datetime, time

import pytest

from nexus.ai.provider import ProviderError
from nexus.core.orchestrator import Orchestrator
from nexus.core.tasks import InvalidTransition, TaskState
from nexus.memory.manager import MemoryError_
from nexus.notifications.manager import in_quiet_hours
from nexus.tools.base import Tool, ToolArgs, ToolResult
from nexus.tools.registry import ToolRegistry
from nexus.security.policy import RiskLevel
from tests.helpers import FakeProvider, call, make_services


class Counter(Tool):
    name = "count_files"
    description = "count"
    category = "filesystem"
    runs = 0

    async def run(self, args, ctx):
        Counter.runs += 1
        return ToolResult.success("42 files", {"count": 42})


class Risky(Tool):
    name = "close_window"
    description = "close"
    risk = RiskLevel.SENSITIVE

    class Args(ToolArgs):
        window: str

    async def run(self, args, ctx):
        return ToolResult.success(f"closed {args.window}")


def _orch(script, **cfg):
    provider = FakeProvider(script)
    s = make_services(provider, memory__auto_create=False, **cfg)
    reg = ToolRegistry()
    reg.register(Counter())
    reg.register(Risky())
    return s, Orchestrator(s, reg), provider


def test_tool_loop_and_persistence():
    async def go():
        s, o, p = _orch([[call("count_files")], "You have 42 files."])
        result = await o.submit("how many files do I have")
        task = await s.tasks.get(result.task_id)
        return result, task, p, s

    result, task, p, s = asyncio.run(go())
    assert result.ok and result.text == "You have 42 files."
    assert result.tools == [{"tool": "count_files", "ok": True, "summary": "42 files"}]
    assert task.state == TaskState.COMPLETED and task.steps[0]["tool"] == "count_files"
    second_call_msgs = p.calls[1]["messages"]
    assert second_call_msgs[-1].role == "tool" and "42" in second_call_msgs[-1].content
    hist = s.store.recent_messages(s.store.latest_conversation(), 10)
    assert [m["role"] for m in hist] == ["user", "assistant"]


def test_unverified_action_claim_is_corrected():
    async def go():
        s, o, p = _orch(["I've closed the window.", "I haven't closed anything yet."])
        return await o.submit("close firefox"), p

    result, p = asyncio.run(go())
    assert result.text == "I haven't closed anything yet."
    assert "SYSTEM CHECK" in p.calls[1]["messages"][-1].content


def test_declined_approval_is_reported_not_executed():
    async def go():
        s, o, p = _orch([[call("close_window", window="firefox")], "Okay, left it open."])
        s.bus.subscribe("tool.approval_required", lambda e: s.approvals.resolve(e.payload["id"], False))
        result = await o.submit("close firefox")
        return result, p

    result, p = asyncio.run(go())
    assert result.tools[0]["ok"] is False
    assert "declined" in p.calls[1]["messages"][-1].content


def test_provider_failure_is_graceful():
    async def go():
        s, o, _ = _orch([ProviderError("connection refused")])
        result = await o.submit("hello")
        task = await s.tasks.get(result.task_id)
        return result, task, s

    result, task, s = asyncio.run(go())
    assert not result.ok and "isn't available" in result.text
    assert task.state == TaskState.FAILED
    assert s.state.state.value == "error"


def test_new_request_preempts_running_one():
    async def go():
        s, o, p = _orch(["fast answer"])  # the cancelled turn never consumes a reply
        p.delay = 0.3
        first = asyncio.create_task(o.submit("first"))
        await asyncio.sleep(0.05)
        p.delay = 0
        second = await o.submit("second")
        return await first, second, s

    first, second, s = asyncio.run(go())
    assert first.cancelled
    assert second.text == "fast answer"


def test_memory_is_injected_into_prompt():
    async def go():
        s, o, p = _orch(["Noted."])
        await s.memory.add("User's main project is NEXUS in ~/NEXUS", kind="project")
        await o.submit("continue my NEXUS project")
        return p

    p = asyncio.run(go())
    context_msg = p.calls[0]["messages"][-2]
    assert context_msg.role == "system" and "main project is NEXUS" in context_msg.content


def test_tool_selection_limits_schemas():
    async def go():
        s, o, p = _orch(["hi"])
        await o.submit("hello there")
        return p

    p = asyncio.run(go())
    names = {t["function"]["name"] for t in p.calls[0]["tools"]}
    assert "close_window" in names  # core tool
    assert "count_files" not in names  # filesystem category not triggered


# ── memory ────────────────────────────────────────────────────────────────


def test_memory_crud_search_and_secret_filter():
    async def go():
        s = make_services()
        m = s.memory
        await m.start()
        a = await m.add("User prefers Zen Browser for web browsing", kind="preference")
        dup = await m.add("User prefers Zen Browser for web browsing")
        await m.add("NEXUS project uses Python 3.14 and PySide6", kind="project", project="NEXUS")
        with pytest.raises(MemoryError_):
            await m.add("my password is hunter2")
        hits = await m.search("which browser do I like")
        upd = await m.update(a.id, content="User prefers Firefox", pinned=True)
        ctx = await m.context_for("anything")
        exported = await m.export()
        deleted = await m.delete(a.id)
        remaining = await m.list()
        return a, dup, hits, upd, ctx, exported, deleted, remaining, m

    a, dup, hits, upd, ctx, exported, deleted, remaining, m = asyncio.run(go())
    assert dup.id == a.id
    assert m.embedding_model == "nomic-embed-text:latest"
    assert hits and hits[0].id == a.id
    assert upd.pinned and upd.content == "User prefers Firefox"
    assert any("Firefox" in line for line in ctx)
    assert "PySide6" in exported
    assert deleted and len(remaining) == 1


_EXTRACTED = '{"memories": [{"content": "User keeps projects in ~/Projects", "kind": "fact", "importance": 0.8}, {"content": "User said hi", "importance": 0.1}]}'


def test_memory_extraction_reuses_the_chat_model_and_threshold():
    """Default: no second model (it would evict the chat model from a 4 GB GPU)."""
    async def go():
        p = FakeProvider([_EXTRACTED])
        s = make_services(p)
        created = await s.memory.extract_from_turn("I keep all my projects in ~/Projects", "Got it.")
        return created, p, s

    created, p, s = asyncio.run(go())
    assert [c.content for c in created] == ["User keeps projects in ~/Projects"]
    assert p.calls[0]["model"] == s.models.active
    # same context size / keep-alive as chat turns, so Ollama doesn't reload or shorten its stay
    opts = p.calls[0]["options"]
    assert opts.context_window == s.config.ai.context_window and opts.keep_alive == s.config.ai.keep_alive


def test_memory_extraction_with_a_separate_fast_model():
    async def go():
        p = FakeProvider([_EXTRACTED])
        s = make_services(p, ai__fast_model="qwen3:0.6b")
        await s.memory.extract_from_turn("I keep all my projects in ~/Projects", "Got it.")
        return p

    p = asyncio.run(go())
    assert p.calls[0]["model"] == "qwen3:0.6b" and p.calls[0]["options"].keep_alive == "2m"


def test_memory_extraction_skips_commands_and_small_talk():
    async def go():
        p = FakeProvider([_EXTRACTED])
        s = make_services(p)
        for text in ("open youtube.com in a new tab", "what's the weather like today", "play some lofi hip hop"):
            assert await s.memory.extract_from_turn(text, "Sure.") == []
        return p

    assert asyncio.run(go()).calls == []


# ── tasks ─────────────────────────────────────────────────────────────────


def test_task_state_machine_and_restart_recovery():
    async def go():
        s = make_services()
        t = await s.tasks.create("do things")
        await s.tasks.set_state(t.id, TaskState.RUNNING)
        with pytest.raises(InvalidTransition):
            await s.tasks.set_state(t.id, TaskState.CREATED)
        await s.tasks.set_plan(t.id, ["a", "b"], current=1, done=[0])
        s.tasks._live.clear()  # simulate a restart
        interrupted = await s.tasks.mark_interrupted_on_startup()
        return t, interrupted, await s.tasks.get(t.id)

    t, interrupted, after = asyncio.run(go())
    assert [i.id for i in interrupted] == [t.id]
    assert after.state == TaskState.INTERRUPTED
    assert after.plan == [{"step": "a", "status": "done"}, {"step": "b", "status": "active"}]


# ── notifications ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "start, end, now, expected",
    [("22:00", "07:00", time(23, 0), True), ("22:00", "07:00", time(6, 59), True), ("22:00", "07:00", time(12, 0), False),
     ("09:00", "17:00", time(12, 0), True), ("", "", time(12, 0), False)],
)
def test_quiet_hours(start, end, now, expected):
    assert in_quiet_hours(start, end, now) is expected


def test_notifications_muted_are_recorded_not_shown():
    async def go():
        s = make_services(notifications__muted=True, notifications__desktop=False)
        from nexus.notifications.manager import NotificationManager

        n = NotificationManager(s)
        shown = []
        s.bus.subscribe("notification.shown", lambda e: shown.append(e))
        rec = await n.notify("Build", "done")
        crit = await n.notify("Disk", "full", priority="critical")
        return rec, crit, shown, await n.history()

    rec, crit, shown, hist = asyncio.run(go())
    assert not rec["delivered"] and crit["delivered"] and len(shown) == 1 and len(hist) == 2


class Broken(Tool):
    name = "draft_thing"
    description = "always fails"
    category = "filesystem"

    async def run(self, args, ctx):
        return ToolResult.failure("Gmail wants you to sign in first")


def _orch_with_broken(script):
    s, o, p = _orch(script)
    o.registry.register(Broken())
    return s, o, p


def test_reply_that_hides_a_failed_step_is_corrected():
    async def go():
        s, o, p = _orch_with_broken([[call("draft_thing"), call("count_files")], "Draft opened and you have 42 files.",
                                     "You have 42 files, but the draft didn't open: Gmail wants you to sign in."])
        return await o.submit("draft it and count my files"), p

    result, p = asyncio.run(go())
    assert "didn't open" in result.text
    assert "draft_thing" in p.calls[2]["messages"][-1].content


def test_hidden_failure_is_appended_if_the_model_insists():
    async def go():
        s, o, p = _orch_with_broken([[call("draft_thing"), call("count_files")], "All done.", "All done."])
        return await o.submit("draft it and count my files")

    result = asyncio.run(go())
    assert result.text.startswith("All done.") and "Not everything worked: draft_thing" in result.text


def test_failure_fixed_by_a_retry_needs_no_apology():
    from nexus.core.orchestrator import _unresolved_failures

    assert _unresolved_failures([{"tool": "a", "ok": False, "summary": "x"}, {"tool": "a", "ok": True, "summary": "y"}]) == []
    assert len(_unresolved_failures([{"tool": "a", "ok": True, "summary": "y"}, {"tool": "b", "ok": False, "summary": "x"}])) == 1


def test_cute_and_normal_mode_keep_separate_notes():
    from tests.helpers import make_services

    async def go():
        s = make_services()
        s.config.modes.current = "cute"
        cute = await s.memory.add("User likes being called pookie bear", kind="preference")
        s.config.modes.current = "normal"
        normal = await s.memory.add("User prefers kitty as terminal emulator", kind="preference")
        seen_normal = [m.content for m in await s.memory.list()]
        found_normal = await s.memory.context_for("what should you call me, pookie bear?")
        cant_touch = (await s.memory.get(cute.id), await s.memory.delete(cute.id))
        s.config.modes.current = "cute"
        seen_cute = [m.content for m in await s.memory.list()]
        return seen_normal, found_normal, cant_touch, seen_cute, normal

    seen_normal, found_normal, cant_touch, seen_cute, normal = asyncio.run(go())
    assert seen_normal == ["User prefers kitty as terminal emulator"]
    assert not any("pookie" in line for line in found_normal)
    assert cant_touch == (None, False)  # normal mode can't read or delete cute mode's notes
    assert seen_cute == ["User likes being called pookie bear"]


def test_old_notes_are_copied_to_both_modes(tmp_path):
    import sqlite3

    from nexus.memory.store import Store

    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.executescript("CREATE TABLE memories (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL DEFAULT 'fact', content TEXT NOT NULL, "
                      "project TEXT, importance REAL NOT NULL DEFAULT 0.5, source TEXT NOT NULL DEFAULT 'user', pinned INTEGER NOT NULL DEFAULT 0, "
                      "access_count INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL DEFAULT 'x', updated_at TEXT NOT NULL DEFAULT 'x', last_accessed TEXT);"
                      "INSERT INTO memories(content) VALUES ('User prefers Zen Browser');")
    con.commit()
    con.close()
    store = Store(db)
    rows = store.query("SELECT content, persona FROM memories ORDER BY persona")
    assert [(r["content"], r["persona"]) for r in rows] == [("User prefers Zen Browser", "cute"), ("User prefers Zen Browser", "normal")]
    Store(db)  # opening again doesn't copy twice
    assert len(Store(db).query("SELECT id FROM memories")) == 2
