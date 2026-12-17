"""Faster, more conversational turns: context budget, early speech, persona."""

from __future__ import annotations

import numpy as np

from nexus.ai.prompts import PERSONALITIES, build_system_prompt
from nexus.ai.provider import ChatMessage, ToolCall
from nexus.core.config import load_config
from nexus.core.orchestrator import fit_to_context
from nexus.voice.engine import chime
from nexus.voice.tts import SentenceBuffer


def test_history_is_trimmed_oldest_first_and_never_the_persona():
    system = ChatMessage("system", "PERSONA " * 200)
    history = [ChatMessage("user" if i % 2 == 0 else "assistant", f"message {i} " + "x" * 900) for i in range(40)]
    tail = [ChatMessage("system", "context"), ChatMessage("user", "latest question")]
    out = fit_to_context(system=system, history=history, tail=tail, tools=None, context_window=6144, reserve=1024)
    assert out[0] is system and out[-2:] == tail
    kept = out[1:-2]
    assert 0 < len(kept) < len(history)
    assert kept == history[-len(kept):], "keeps the most recent history"
    assert sum(len(m.content) for m in out) // 3 < 6144 - 1024


def test_trim_never_starts_on_an_orphaned_tool_result():
    call = ToolCall("get_datetime", {})
    history = [ChatMessage("user", "x" * 3000), ChatMessage("assistant", "", tool_calls=[call]),
               ChatMessage("tool", "y" * 3000, tool_name="get_datetime"), ChatMessage("assistant", "ok"),
               ChatMessage("user", "hi"), ChatMessage("assistant", "hey")]
    out = fit_to_context(system=ChatMessage("system", "s"), history=history, tail=[ChatMessage("user", "q")],
                         tools=None, context_window=2400, reserve=200)
    assert out[1].role != "tool"


def test_nothing_trimmed_when_it_fits():
    history = [ChatMessage("user", "hi"), ChatMessage("assistant", "hey")]
    out = fit_to_context(system=ChatMessage("system", "s"), history=history, tail=[ChatMessage("user", "q")],
                         tools=[{"type": "function", "function": {"name": "x"}}], context_window=6144, reserve=1024)
    assert out[1:3] == history


def test_first_words_are_spoken_before_the_first_sentence_ends():
    b = SentenceBuffer()
    out = []
    for piece in "Right, so the thing about Hyprland configs, honestly, is that they never stay simple".split(" "):
        out += b.push(piece + " ")
    assert out and out[0].endswith(",") and len(out[0]) >= 20, out
    # after the first release, back to whole sentences
    rest = b.push("for long. Anyway it works. ")
    assert rest == ["is that they never stay simple for long.", "Anyway it works."] or rest[-1] == "Anyway it works."


def test_short_first_sentences_are_not_split():
    b = SentenceBuffer()
    assert b.push("Sure, opening it. ") == ["Sure, opening it."]


def test_chime_is_short_and_quiet():
    c = chime(22050)
    assert c.dtype == np.int16 and 0.1 < len(c) / 22050 < 0.2
    assert np.abs(c).max() < 0.2 * 32767


def test_companion_persona_is_default_and_conversational():
    cfg = load_config()
    assert cfg.general.personality == "default"
    p = PERSONALITIES["default"]
    assert "chat, not a command line" in p and "Never a bare" in p and "never reuse this wording" in p
    assert "never say you opened, changed, found or did anything unless a tool" in p  # honesty kept
    assert "butler" in PERSONALITIES and "concise" in PERSONALITIES
    voice = build_system_prompt(voice=True)
    assert "no wake word needed" in voice and "markdown" in voice


def test_speed_defaults():
    ai = load_config().ai
    assert ai.fast_model == "" and ai.embed_on_cpu and ai.warm_up
    assert ai.context_window == 8192 and ai.keep_alive == "60m" and ai.temperature <= 0.5
    v = load_config().voice
    assert v.ack == "chime" and v.followup_seconds >= 10 and v.audio.end_silence_seconds <= 0.7


def test_sentence_cut_counts_whole_sentences_and_skips_abbreviations():
    from nexus.core.orchestrator import _sentence_cut

    text = "Sure, Dr. Smith is in. It runs fine! Third one. Fourth one. "
    assert text[: _sentence_cut(text, 3)] == "Sure, Dr. Smith is in. It runs fine! Third one."
    assert _sentence_cut("Only one so far. And half", 2) is None


def test_spoken_replies_stop_after_the_sentence_cap():
    import asyncio

    from tests.helpers import FakeProvider, make_services
    from nexus.core.orchestrator import Orchestrator
    from nexus.tools.builtin import build_registry

    long = "One thing. Two things. Three things. Four things. Five things."

    async def go(text, modality):
        p = FakeProvider([long])
        s = make_services(p)
        chunks = []
        s.bus.subscribe("conversation.response_chunk", lambda e: chunks.append(e.payload.get("text", "")))
        r = await Orchestrator(s, build_registry([])).submit(text, modality=modality)
        await asyncio.sleep(0.05)
        return r.text, "".join(chunks)

    reply, spoken = asyncio.run(go("tell me something", "voice"))
    assert reply == "One thing. Two things. Three things." and "Four" not in spoken
    assert asyncio.run(go("explain something in detail", "voice"))[0] == long
    assert asyncio.run(go("tell me something", "text"))[0] == long


def test_queued_or_playing_without_a_tool_counts_as_an_action_claim():
    from nexus.core.orchestrator import _ACTION_CLAIM

    for claim in ("I've got some Radiohead queued up for you.", "Paranoid Android is playing now.", "I've put it on."):
        assert _ACTION_CLAIM.search(claim), claim
    assert not _ACTION_CLAIM.search("Want me to put something on?")


# ── context overflow (regression: "request (6631 tokens) exceeds the available context size") ──


def _tool_schema(name: str, size: int) -> dict:
    return {"type": "function", "function": {"name": name, "description": "d" * size, "parameters": {}}}


def test_fit_turn_drops_history_then_shrinks_old_tool_output_then_optional_tools():
    from nexus.core.orchestrator import _message_tokens, _tools_tokens, fit_turn

    system = ChatMessage("system", "persona " * 300)
    history = [ChatMessage("user", "old " * 400), ChatMessage("assistant", "reply " * 400)]
    request = ChatMessage("user", "what's using my disk?")
    call = ToolCall("inspect_disk_usage", {})
    turn = [ChatMessage("assistant", "", tool_calls=[call]), ChatMessage("tool", "x" * 9000, tool_name="inspect_disk_usage"),
            ChatMessage("assistant", "", tool_calls=[call]), ChatMessage("tool", "y" * 9000, tool_name="inspect_disk_usage")]
    msgs = [system, *history, ChatMessage("system", "note"), request, *turn]
    tools = [_tool_schema("run_command", 500), _tool_schema("browser_type", 3000), _tool_schema("create_routine", 6000)]

    out, out_tools = fit_turn(msgs, tools, request=request, budget=5000, keep_tools={"run_command"})
    total = sum(_message_tokens(m) for m in out) + _tools_tokens(out_tools)
    assert total <= 5000
    assert out[0] is system and request in out, "persona and the request always survive"
    assert history[0] not in out, "oldest history goes first"
    assert "run_command" in {t["function"]["name"] for t in out_tools}, "core/used tools are kept"
    assert len(out[-3].content) < 9000, "earlier tool output was shortened"
    assert msgs[-3].content == "x" * 9000, "the caller's list is not modified"


def test_overflowing_turn_retries_smaller_instead_of_failing():
    import asyncio

    from tests.helpers import FakeProvider, make_services
    from nexus.ai.provider import ProviderError
    from nexus.core.orchestrator import Orchestrator
    from nexus.tools.builtin import build_registry

    class StrictProvider(FakeProvider):
        """Rejects the first call like Ollama does when the estimate was off."""
        async def stream_chat(self, model, messages, *, tools=None, options=None):
            if not self.calls:
                self.calls.append({"messages": messages, "tools": tools})
                raise ProviderError('Ollama HTTP 400: {"error":"request (6631 tokens) exceeds the available context size (6144 tokens), try increasing it"}')
            async for chunk in super().stream_chat(model, messages, tools=tools, options=options):
                yield chunk

    async def go():
        p = StrictProvider(["Biryani, obviously."])
        s = make_services(p)
        r = await Orchestrator(s, build_registry([])).submit("what's the best rice dish?", modality="voice")
        return r, p

    r, p = asyncio.run(go())
    assert r.ok and r.text == "Biryani, obviously."
    assert len(p.calls) == 2


def test_long_conversation_with_big_tool_results_stays_inside_the_window():
    import asyncio

    from tests.helpers import FakeProvider, make_services
    from nexus.core.orchestrator import Orchestrator, _message_tokens, _tools_tokens
    from nexus.tools.builtin import build_registry

    async def go():
        script = []
        for _ in range(8):
            script += [[ToolCall("get_datetime", {})], "It's late. " * 60]
        p = FakeProvider(script)
        s = make_services(p)
        o = Orchestrator(s, build_registry([]))
        for i in range(8):
            await o.submit(f"check the system, file and browser tabs and tell me everything {i} " + "pad " * 300, modality="voice")
        return p, s

    p, s = asyncio.run(go())
    budget = s.config.ai.context_window - min(s.config.ai.max_output_tokens, 768) - 256
    for c in p.calls:
        assert sum(_message_tokens(m) for m in c["messages"]) + _tools_tokens(c["tools"]) <= budget
