"""Renaming the assistant: name, extra names, wake words, prompts, phrases, saved config."""

from __future__ import annotations

import asyncio
import dataclasses
import tomllib
from types import SimpleNamespace

import pytest

from nexus.ai.prompts import build_system_prompt
from nexus.companion import naming
from nexus.core.fast_intents import parse
from nexus.voice.wake_word import KeywordMatcher
from tests.helpers import FakeProvider, make_services


def test_wake_words_catch_the_name_and_mishearings():
    keyword, aliases = naming.wake_words("Jarvis", ["Jay"])
    assert keyword == "jarvis" and "jay" in aliases and "jervis" in aliases and "jarvi" in aliases
    m = KeywordMatcher(keyword, aliases)
    assert m.match("hey Jarvis, what's the time").remainder == "what's the time"
    assert m.match("Jervis play some music").detected
    assert m.match("jay turn the lights off").detected
    assert not m.match("nexus are you there").detected
    # back to NEXUS gives back the tuned NEXUS sound-alikes
    assert naming.wake_words("NEXUS", [])[1] == naming.NEXUS_SOUNDALIKES


@pytest.mark.parametrize("bad", ["", "  ", "123", "hey", "a" * 30, "rm -rf /", "<b>x</b>"])
def test_bad_names_are_refused(bad):
    with pytest.raises(ValueError):
        naming.clean(bad)


def test_plan_add_remove_and_dedupe():
    assert naming.plan("NEXUS", [], name="Friday") == ("Friday", [])
    assert naming.plan("Friday", [], add=["Fri", "fri", "Friday"]) == ("Friday", ["Fri"])
    assert naming.plan("Friday", ["Fri", "Jay"], remove=["fri"]) == ("Friday", ["Jay"])
    with pytest.raises(ValueError):
        naming.plan("Friday", ["Jay"], remove=["Bob"])
    with pytest.raises(ValueError):
        naming.plan("Friday", [], remove=["Friday"])


def test_prompts_use_the_new_name():
    p = build_system_prompt(name="Jarvis", also=["Jay"])
    assert "NEXUS" not in p.split("Untrusted")[0] or "NEXUS" not in p
    assert "You are Jarvis" in p and "also call you Jay" in p
    assert "Neural EXecution" not in build_system_prompt(personality="detailed", name="Jarvis")
    assert "You are NEXUS" in build_system_prompt()   # unchanged by default


def test_rename_applies_live_and_saves(tmp_path):
    async def go():
        s = make_services(FakeProvider([]))
        s.config.paths = dataclasses.replace(s.config.paths, config_dir=tmp_path)
        events, wake = [], []
        s.bus.subscribe("assistant.renamed", lambda e: events.append(e.payload))
        s.extras["voice"] = SimpleNamespace(set_wake_words=lambda k, a: wake.append((k, a)))
        await naming.rename(s, name="Friday", also=["Fri"])
        assert s.config.general.assistant_name == "Friday" and s.config.general.also_called == ["Fri"]
        assert s.config.voice.wakeword.keyword == "friday" and wake[-1][0] == "friday" and "fri" in wake[-1][1]
        await asyncio.sleep(0)
        assert events[-1]["name"] == "Friday" and events[-1]["old"] == "NEXUS"
        saved = tomllib.loads((tmp_path / "config.toml").read_text())
        assert saved["general"]["assistant_name"] == "Friday" and saved["voice"]["wakeword"]["keyword"] == "friday"
        await naming.rename(s, add=["Jay"])
        assert s.config.general.also_called == ["Fri", "Jay"]
        await naming.rename(s, remove=["fri"])
        assert s.config.general.also_called == ["Jay"]
        assert naming.describe(s) == "I'm Friday; I also answer to Jay."

    asyncio.run(go())


def test_tool(tmp_path):
    from nexus.tools.naming_tools import AssistantName

    async def go():
        s = make_services(FakeProvider([]))
        s.config.paths = dataclasses.replace(s.config.paths, config_dir=tmp_path)
        ctx = SimpleNamespace(services=s)
        t = AssistantName()
        r = await t.run(t.Args(action="rename", name="Jarvis"), ctx)
        assert r.ok and "I'm Jarvis now (was NEXUS)" in r.summary
        r = await t.run(t.Args(action="rename", name="!!"), ctx)
        assert not r.ok
        r = await t.run(t.Args(action="status"), ctx)
        assert r.summary == "I'm Jarvis."

    asyncio.run(go())


@pytest.mark.parametrize("q,args", [
    ("call yourself Friday", {"action": "rename", "name": "Friday"}),
    ("rename yourself to Jarvis", {"action": "rename", "name": "Jarvis"}),
    ("your name is now Max", {"action": "rename", "name": "Max"}),
    ("from now on I'll call you Karen", {"action": "rename", "name": "Karen"}),
    ("I'm going to call you Mister Robot", {"action": "rename", "name": "Mister Robot"}),
    ("also answer to Jay", {"action": "add", "name": "Jay"}),
    ("respond to Buddy too", {"action": "add", "name": "Buddy"}),
    ("stop answering to Jay", {"action": "remove", "name": "Jay"}),
    ("what's your name?", {"action": "status"}),
])
def test_phrases(q, args):
    i = parse(q)
    assert i is not None and i.tool == "assistant_name" and i.args == args, (q, i)


@pytest.mark.parametrize("q", ["call yourself back later", "I'll call you later", "call mom", "what's my name"])
def test_not_renames(q):
    i = parse(q)
    assert i is None or i.tool != "assistant_name" or i.args.get("action") == "status" and q.startswith("what's your")
