"""Timers, focus mode, to-dos, calculator, units, credits and health checks."""
from __future__ import annotations

import asyncio
import time

import httpx
import numpy as np
import pytest

from nexus.companion import calc
from nexus.companion.timers import Timers, TodoList, fmt_duration
from nexus.tools.productivity import parse_duration
from tests.helpers import FakeProvider, make_services


def test_calculator_is_exact_and_safe():
    assert calc.evaluate("23*47") == 1081
    assert calc.evaluate("15% of 80") == 12
    assert calc.evaluate("what is 2 to the power of 10?") == 1024
    assert calc.evaluate("(3+4)^2") == 49
    assert calc.evaluate("2(3+4)") == 14
    assert calc.evaluate("100 + 15%") == pytest.approx(115)
    assert calc.evaluate("sqrt(2) times 40") == pytest.approx(56.5685, rel=1e-4)
    assert calc.pretty(1081.0) == "1,081" and calc.pretty(0.1 + 0.2) == "0.3"
    for evil in ("__import__('os').system('ls')", "open('/etc/passwd')", "9**9**9**9", "().__class__", "factorial(10000)"):
        with pytest.raises(calc.CalcError):
            calc.evaluate(evil)
    with pytest.raises(calc.CalcError):
        calc.evaluate("1/0")


def test_unit_conversion():
    assert calc.convert(5, "km", "miles") == pytest.approx(3.10686, rel=1e-5)
    assert calc.convert(72, "fahrenheit", "celsius") == pytest.approx(22.2222, rel=1e-4)
    assert calc.convert(1, "GiB", "MB") == pytest.approx(1073.741824)
    with pytest.raises(calc.CalcError):
        calc.convert(1, "kg", "km")


def test_durations():
    assert parse_duration("10 min") == 600
    assert parse_duration("1h 30m") == 5400
    assert parse_duration("90 seconds") == 90
    assert parse_duration("1:30") == 90
    assert parse_duration("5") == 300
    assert parse_duration("soon") is None
    assert fmt_duration(125) == "2 min 5 s" and fmt_duration(3600) == "1 h" and fmt_duration(45) == "45 s"


def test_timer_rings_says_it_and_survives_a_restart(tmp_path):
    async def go():
        s = make_services(FakeProvider([]))
        said, changes = [], []
        s.bus.subscribe("voice.say", lambda e: said.append(e.payload["text"]))
        s.bus.subscribe("timers.changed", lambda e: changes.append(len(e.payload["items"])))
        t = Timers(s)
        await t.start()
        await t.add(0.2, "tea")
        long = await t.add(3600, "pasta")
        await asyncio.sleep(0.4)
        assert said == ["Ding! Your tea timer is done. Say snooze for five more minutes."]
        assert [x.label for x in t.list()] == ["pasta"]
        await t.stop()
        again = Timers(s)  # restart: the saved one comes back
        await again.start()
        assert [x.id for x in again.list()] == [long.id]
        assert [x.label for x in await again.cancel("pasta")] == ["pasta"] and not again.list()
        await again.stop()
        return changes

    changes = asyncio.run(go())
    assert changes[:3] == [0, 1, 2]


def test_focus_mode_silences_and_restores(monkeypatch):
    from nexus.companion import timers as T

    dnd = []

    async def fake_dnd(on, services=None):
        dnd.append(on)

    monkeypatch.setattr(T, "_swaync_dnd", fake_dnd)

    async def go():
        s = make_services(FakeProvider([]))

        class P:
            quiet_until = 0.0

        s.extras["proactive"] = P()
        t = Timers(s)
        await t.start()
        await t.start_focus(25)
        state = (s.config.notifications.muted, s.extras["proactive"].quiet_until > time.time())
        await t.cancel("focus")
        after = (s.config.notifications.muted, s.extras["proactive"].quiet_until)
        await t.stop()
        return state, after

    state, after = asyncio.run(go())
    assert state == (True, True) and after == (False, 0.0) and dnd == [True, False]


def test_todo_list(tmp_path):
    todos = TodoList(tmp_path)
    todos.add("buy milk")
    todos.add("email Sam about the trip")
    assert [t.text for t in todos.match("sam")] == ["email Sam about the trip"]
    assert todos.complete("milk")[0].done
    assert [t.text for t in todos.open()] == ["email Sam about the trip"]
    assert todos.clear_done() == 1
    assert todos.remove("#2")[0].id == 2 and todos.open() == []


def test_new_tools_are_registered_and_offered():
    from nexus.core.tool_selector import _PATTERNS
    from nexus.tools.builtin import build_registry

    reg = build_registry()
    for name in ("set_timer", "focus_mode", "add_todo", "calculate", "convert_units", "microphone", "voice_credits"):
        assert reg.get(name) is not None
    assert _PATTERNS["productivity"].search("set a timer for ten minutes")
    assert _PATTERNS["productivity"].search("what's on my to-do list")
    assert not _PATTERNS["productivity"].search("open firefox please")


def test_credits_switch_to_the_local_voice_before_running_out(monkeypatch, tmp_path):
    from nexus.core.config import TTSConfig
    from nexus.voice import tts as T

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setattr(T, "elevenlabs_key", lambda: "k")
    el = T.ElevenLabsTTS(TTSConfig(engine="elevenlabs", elevenlabs_voice_id="v", elevenlabs_monthly_chars=1000,
                                   elevenlabs_reserve_chars=50))
    local = []

    class Local:
        sample_rate = 24000

        async def load(self):
            pass

        async def synthesize(self, text):
            local.append(text)
            return np.ones(4, np.int16)

    el.local = Local()

    def handler(r):
        if r.method == "GET":
            return httpx.Response(200, json={"character_count": 900, "character_limit": 1000})
        return httpx.Response(200, content=b"\0\0" * 4)

    el._client, el._key = httpx.AsyncClient(transport=httpx.MockTransport(handler)), "k"
    asyncio.run(el.synthesize("Short one."))  # 100 left, needs 10 + 50 reserve: cloud
    assert local == []
    asyncio.run(el.synthesize("x" * 80))  # 90 left after counting, needs 80 + 50: local
    assert local == ["x" * 80]
    c = asyncio.run(el.credits())
    assert c["source"] == "elevenlabs" and c["left"] == 90


def test_health_checks_read_the_machine():
    from nexus.companion.proactive import cpu_temperature, memory_pressure

    t = cpu_temperature()
    assert t is None or 0 < t < 130
    m = memory_pressure()
    assert m is None or 0 <= m[0] <= 100


def test_notification_listener_handles_huge_lines():
    """Notifications with images are single lines far above asyncio's 64 KiB default."""
    import inspect

    from nexus.companion.listener import NotificationListener

    assert "limit=" in inspect.getsource(NotificationListener._run)


def test_maths_symbols_after_digits_offer_the_calculator():
    from nexus.core.tool_selector import _PATTERNS

    for q in ("what's 17.5% of 2340?", "23*47", "2^10", "12+30"):
        assert _PATTERNS["productivity"].search(q), q
    assert _PATTERNS["system"].search("is my mic muted?")


@pytest.mark.parametrize("q,tool", [
    ("set a 15 second tea timer", "set_timer"), ("set a timer for ten minutes for the pasta", "set_timer"),
    ("cancel the pasta timer", "cancel_timer"), ("how long is left on my timer?", "list_timers"),
    ("focus mode for 45 minutes", "focus_mode"), ("stop focus mode", "focus_mode"),
    ("add buy milk and email Sam to my to-do list", "add_todo"), ("what's on my to-do list?", "list_todos"),
    ("tick off buy milk", "complete_todo"), ("what's 17.5% of 2340?", "calculate"), ("23*47", "calculate"),
    ("convert 72 fahrenheit to celsius", "convert_units"), ("how many ounces in 2 pounds", "convert_units"),
    ("is my mic muted?", "microphone"), ("set my mic to 60%", "microphone"),
    ("how many voice credits do I have left?", "voice_credits"),
])
def test_fast_intents_catch_obvious_requests(q, tool):
    from nexus.core.fast_intents import parse

    assert parse(q).tool == tool


@pytest.mark.parametrize("q", [
    "set a timer for 10 minutes and then open spotify", "open firefox", "what's the weather", "what is 2fa",
    "stop listening", "what time is it", "add a new file to my project", "play some music for 10 minutes",
    "what's the capital of france", "remind me in 5 minutes to call mum", "I need 3 things from the store",
])
def test_fast_intents_leave_everything_else_to_the_model(q):
    from nexus.core.fast_intents import parse

    assert parse(q) is None


def test_fast_path_runs_the_tool_and_the_model_only_phrases_it():
    from nexus.core.orchestrator import Orchestrator
    from nexus.tools.builtin import build_registry

    async def go():
        p = FakeProvider(["That's 1,081!"])
        s = make_services(p)
        o = Orchestrator(s, build_registry([]))
        result = await o.submit("what's 23*47?")
        return result, p

    result, p = asyncio.run(go())
    assert result.tools[0]["tool"] == "calculate" and result.tools[0]["summary"].endswith("= 1,081")
    assert result.text == "That's 1,081!"
    assert len(p.calls) == 1 and p.calls[0]["tools"] is None  # one short call, no tool schemas
    assert "= 1,081" in p.calls[0]["messages"][-1].content


def test_announcements_return_nexus_to_idle():
    """A timer's spoken 'Ding!' used to leave NEXUS (and the island) 'speaking' forever."""
    from nexus.core.state import AssistantState
    from nexus.voice.engine import VoiceEngine

    async def go():
        s = make_services(FakeProvider([]))
        e = object.__new__(VoiceEngine)

        class Player:
            playing = False

            async def wait_idle(self, timeout=None):
                return True

        class Orch:
            busy = False

        e.s, e.player, e.orch, e.mode, e._speech_queue = s, Player(), Orch(), "sleep", asyncio.Queue()
        e._synthesizing = False
        await s.state.set_state(AssistantState.SPEAKING)
        await e._settle_after_speech()
        settled = s.state.state
        await s.state.set_state(AssistantState.SPEAKING)
        e.mode = "followup"  # a reply in a conversation: the follow-up logic owns the state
        await e._settle_after_speech()
        return settled, s.state.state

    settled, kept = asyncio.run(go())
    assert settled == AssistantState.IDLE and kept == AssistantState.SPEAKING


def test_run_command_reports_a_missing_program_instead_of_crashing(tmp_path):
    from nexus.tools.base import ToolContext
    from nexus.tools.terminal import RunCommand

    async def go():
        s = make_services(FakeProvider([]))
        tool = RunCommand()
        args = tool.Args(command="./nexus-test-does-not-exist.sh", cwd="~")
        return await tool.run(args, ToolContext(services=s, cancel=asyncio.Event(), trace_id="t"))

    res = asyncio.run(go())
    assert not res.ok and "no such program" in res.error


@pytest.mark.skipif(not hasattr(__import__("os"), "sched_getscheduler"), reason="Linux scheduling only")
def test_realtime_threads_are_dropped(monkeypatch):
    import os

    from nexus.voice import audio_io

    policies = {"11": os.SCHED_RR, "12": os.SCHED_OTHER}
    changed = []
    monkeypatch.setattr(os, "listdir", lambda path: list(policies))
    monkeypatch.setattr(os, "sched_getscheduler", lambda tid: policies[str(tid)])
    monkeypatch.setattr(os, "sched_setscheduler", lambda tid, pol, param: changed.append((tid, pol)))
    assert audio_io.drop_realtime() == 1 and changed == [(11, os.SCHED_OTHER | os.SCHED_RESET_ON_FORK)]


def _bare_engine(s, mode="sleep"):
    from nexus.voice.engine import VoiceEngine

    e = object.__new__(VoiceEngine)

    class Player:
        playing = False

    class Orch:
        busy = False

    e.s, e.player, e.orch, e.mode, e._speech_queue = s, Player(), Orch(), mode, asyncio.Queue()
    e._synthesizing, e._quiet_since = False, None
    return e


def test_waits_for_the_sentence_still_being_made():
    """The player goes quiet between sentences while the next is synthesized; that gap must
    not count as 'done speaking' (it flipped NEXUS to follow-up mid-reply)."""
    import time

    async def go():
        e = _bare_engine(make_services(FakeProvider([])))
        e._synthesizing = True

        async def finish_later():
            await asyncio.sleep(0.4)
            e._synthesizing = False
        asyncio.get_running_loop().create_task(finish_later())
        t = time.monotonic()
        await e._wait_speech_done(5)
        return time.monotonic() - t

    assert asyncio.run(go()) >= 0.4


def test_safety_net_settles_a_forgotten_speaking_state():
    from nexus.core.state import AssistantState

    async def go():
        s = make_services(FakeProvider([]))
        out = []
        for mode, want in (("sleep", AssistantState.IDLE), ("followup", AssistantState.LISTENING)):
            e = _bare_engine(s, mode)
            await s.state.set_state(AssistantState.SPEAKING)
            await e._settle_if_done(100.0)
            still = s.state.state          # not yet: only just went quiet
            await e._settle_if_done(102.5)
            out.append((still, s.state.state, want))
        return out

    for still, got, want in asyncio.run(go()):
        assert still == AssistantState.SPEAKING and got == want


def test_pause_resume_snooze_and_stopwatch():
    async def go():
        s = make_services(FakeProvider([]))
        said = []
        s.bus.subscribe("voice.say", lambda e: said.append(e.payload["text"]))
        t = Timers(s)
        await t.start()
        tea = await t.add(0.3, "tea")
        await t.pause("tea")
        await asyncio.sleep(0.4)
        assert not said and tea.paused_left is not None  # paused: didn't ring
        await t.resume("tea")
        await asyncio.sleep(0.45)
        assert len(said) == 1
        again = await t.snooze(0.1)
        assert again and again.label == "tea" and await t.snooze() is None  # only once per ring
        await asyncio.sleep(0.25)
        assert len(said) == 2
        sw = await t.stopwatch("run")
        await asyncio.sleep(0.2)
        assert sw.elapsed >= 0.2 and "run stopwatch" in sw.describe()
        await t.pause("run")
        frozen = sw.elapsed
        await asyncio.sleep(0.1)
        assert sw.elapsed == frozen
        await t.stop()
        reloaded = Timers(s)  # a paused stopwatch survives a restart
        await reloaded.start()
        assert [x.kind for x in reloaded.list()] == ["stopwatch"]
        await reloaded.stop()

    asyncio.run(go())


def test_say_that_again_phrases():
    from nexus.voice.engine import REPEAT_WORDS

    for said in ("say that again", "sorry, can you repeat that?", "what did you say", "pardon", "come again?"):
        assert REPEAT_WORDS.match(said), said
    for said in ("say that again to my mom", "repeat after me hello", "what did you say about the weather"):
        assert not REPEAT_WORDS.match(said), said


def test_quiet_apps_match_class_or_title():
    from types import SimpleNamespace as W

    from nexus.companion.proactive import quiet_app

    apps = ["obs", "meet.google.com"]
    assert quiet_app(W(app_class="com.obsproject.Studio", title="OBS 31"), apps)
    assert quiet_app(W(app_class="zen", title="Standup - meet.google.com"), apps)
    assert not quiet_app(W(app_class="kitty", title="nvim"), apps)
    assert not quiet_app(W(app_class="obsidian", title="Notes"), apps)
