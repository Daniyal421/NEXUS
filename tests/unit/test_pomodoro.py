"""Pomodoro: work rounds with breaks, long break every 4th, skip, status, stop, phrases."""

from __future__ import annotations

import asyncio

import pytest

from nexus.core.fast_intents import parse as detect
from tests.helpers import FakeProvider, make_services


@pytest.fixture
def timers(monkeypatch):
    from nexus.companion import timers as T

    dnd = []

    async def fake_dnd(on, services=None):
        dnd.append(on)

    monkeypatch.setattr(T, "_swaync_dnd", fake_dnd)
    s = make_services(FakeProvider([]))
    said = []

    async def capture(ev):
        said.append(ev.payload["text"])

    s.bus.subscribe("voice.say", capture)
    tm = T.Timers(s)
    tm.dnd, tm.said = dnd, said
    return tm


def test_rounds_breaks_and_long_break(timers):
    async def go():
        tm = timers
        t = await tm.start_pomodoro(work=25, short=5, long=15, rounds=5, every=4)
        assert t.kind == "focus" and t.label == "Pomodoro 1/5" and tm.dnd == [True]
        for rnd in range(1, 5):
            work = next(x for x in tm.items.values() if x.kind == "focus")
            await tm._ring(work)
            brk = next(x for x in tm.items.values() if x.kind == "break")
            assert brk.label == f"Break {rnd}/5"
            assert brk.seconds == (15 * 60 if rnd == 4 else 5 * 60)   # long break after round 4
            await tm._ring(brk)
            assert tm.pomodoro["round"] == rnd + 1
        last = next(x for x in tm.items.values() if x.kind == "focus")
        await tm._ring(last)
        assert tm.pomodoro is None and not tm.items
        await asyncio.sleep(0)
        assert "all 5 rounds done" in tm.said[-1]
        assert tm.dnd[-1] is False   # Do Not Disturb off again at the end

    asyncio.run(go())


def test_skip_status_and_stop(timers):
    async def go():
        tm = timers
        await tm.start_pomodoro(rounds=3)
        assert "Round 1 of 3, focus" in tm.pomodoro_status()
        said = await tm.skip_pomodoro()
        assert "Round 1 of 3 done" in said and any(x.kind == "break" for x in tm.items.values())
        said = await tm.skip_pomodoro()
        assert "Round 2 of 3" in said and tm.pomodoro_status().startswith("Round 2 of 3, focus")
        p = await tm.stop_pomodoro()
        assert p["round"] == 2 and tm.pomodoro is None and not tm.items
        assert tm.pomodoro_status() == "" and await tm.skip_pomodoro() == ""

    asyncio.run(go())


def test_cancelling_the_phase_ends_the_run(timers):
    async def go():
        tm = timers
        await tm.start_pomodoro()
        await tm.cancel("all")
        assert tm.pomodoro is None

    asyncio.run(go())


@pytest.mark.parametrize("q,args", [
    ("start a pomodoro", {"action": "start"}),
    ("pomodoro 50/10, 3 rounds", {"action": "start", "rounds": 3, "work": 50.0, "short_break": 10.0}),
    ("start a pomodoro with 45 minute sessions and 10 minute breaks", {"action": "start", "work": 45.0, "short_break": 10.0}),
    ("skip the break", {"action": "skip"}),
    ("how's my pomodoro going", {"action": "status"}),
    ("stop the pomodoro", {"action": "stop"}),
])
def test_phrases(q, args):
    intent = detect(q)
    assert intent is not None and intent.tool == "pomodoro", q
    assert intent.args == args, (q, intent.args)


def test_focus_mode_phrase_still_goes_to_focus_mode():
    assert detect("focus mode for 45 minutes").tool == "focus_mode"
