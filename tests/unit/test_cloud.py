"""Optional cloud models: routing, streaming tool calls, usage and the monthly limit (no network)."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from nexus.ai.cloud_provider import CloudProvider, CloudSpec
from nexus.ai.provider import ChatChunk, ChatMessage, collect
from nexus.ai.router import CloudLimitReached, RouterProvider


class FakeLocal:
    name = "ollama"

    def __init__(self):
        self.calls = []

    async def list_models(self):
        return []

    async def stream_chat(self, model, messages, *, tools=None, options=None):
        self.calls.append(model)
        yield ChatChunk(text="local", done=True)

    async def close(self):
        pass


def _sse(*events):
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"


def _openai_transport(seen):
    def handler(request: httpx.Request):
        seen.append(json.loads(request.content))
        assert request.headers["authorization"] == "Bearer test-key"
        body = _sse(
            {"choices": [{"delta": {"content": "Hel"}}]},
            {"choices": [{"delta": {"content": "lo"}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "get_weather", "arguments": '{"pla'}}]}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": 'ce": "Oslo"}'}}]}}]},
            {"choices": [], "usage": {"prompt_tokens": 1000, "completion_tokens": 500}},
        )
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})
    return httpx.MockTransport(handler)


def _router(tmp_path, limit=5.0, local=None):
    cfg = SimpleNamespace(cloud={"moonshot": {"models": ["kimi-k3"], "price_in": 3, "price_out": 15}},
                          cloud_monthly_limit_usd=limit, timeout_seconds=10)
    events = []
    r = RouterProvider(local or FakeLocal(), cfg, tmp_path / "usage.json", on_cloud=events.append,
                       key_reader=lambda name: "test-key")
    return r, events


def test_plain_model_names_stay_local(tmp_path):
    local = FakeLocal()
    r, events = _router(tmp_path, local=local)
    out = asyncio.run(collect(r.stream_chat("qwen3:4b-instruct", [ChatMessage("user", "hi")])))
    assert out.text == "local" and local.calls == ["qwen3:4b-instruct"] and events == []
    assert not r.is_cloud("hf.co/some/model") and r.is_cloud("moonshot/kimi-k3")


def test_cloud_call_streams_text_and_tool_calls_and_counts_cost(tmp_path):
    r, events = _router(tmp_path)
    seen = []
    provider = r._cloud(r.specs()["moonshot"])
    provider._client = httpx.AsyncClient(transport=_openai_transport(seen))
    msgs = [ChatMessage("user", "weather?"),
            ChatMessage("assistant", "", tool_calls=[__import__("nexus.ai.provider", fromlist=["ToolCall"]).ToolCall("x", {}, "c0")]),
            ChatMessage("tool", "{}", tool_name="x", tool_call_id="c0")]
    out = asyncio.run(collect(r.stream_chat("moonshot/kimi-k3", msgs, tools=[{"type": "function", "function": {"name": "get_weather"}}])))
    assert out.text == "Hello"
    assert out.tool_calls[0].name == "get_weather" and out.tool_calls[0].arguments == {"place": "Oslo"}
    assert seen[0]["model"] == "kimi-k3" and seen[0]["messages"][2]["tool_call_id"] == "c0"
    usage = r.usage.load()
    assert usage["usd"] == pytest.approx((1000 * 3 + 500 * 15) / 1e6) and usage["calls"] == 1
    assert [e["phase"] for e in events] == ["sending", "done"]


def test_monthly_limit_blocks_cloud_calls(tmp_path):
    r, events = _router(tmp_path, limit=0.01)
    r.usage.add("moonshot/kimi-k3", 0, 0, 0.02)
    with pytest.raises(CloudLimitReached):
        asyncio.run(collect(r.stream_chat("moonshot/kimi-k3", [ChatMessage("user", "hi")])))
    assert events == []  # nothing was sent


def test_missing_key_is_a_clear_error(tmp_path):
    cfg = SimpleNamespace(cloud={"openrouter": {"models": ["x"]}}, cloud_monthly_limit_usd=5, timeout_seconds=10)
    r = RouterProvider(FakeLocal(), cfg, tmp_path / "u.json", key_reader=lambda n: "")
    with pytest.raises(Exception, match="openrouter.key"):
        asyncio.run(collect(r.stream_chat("openrouter/x", [ChatMessage("user", "hi")])))


def test_anthropic_tool_use_round_trip():
    spec = CloudSpec.from_config("anthropic", {"models": ["claude-sonnet-5-5"]})
    seen = []

    def handler(request):
        body = json.loads(request.content)
        seen.append(body)
        return httpx.Response(200, json={"content": [{"type": "text", "text": "Checking."},
                                                     {"type": "tool_use", "id": "t1", "name": "get_weather", "input": {"place": "Oslo"}}],
                                         "usage": {"input_tokens": 10, "output_tokens": 5}})

    p = CloudProvider(spec, "k")
    p._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    out = asyncio.run(collect(p.stream_chat("claude-sonnet-5-5", [ChatMessage("system", "be brief"), ChatMessage("user", "weather?")],
                                            tools=[{"type": "function", "function": {"name": "get_weather", "parameters": {"type": "object"}}}])))
    assert out.text == "Checking." and out.tool_calls[0].arguments == {"place": "Oslo"}
    assert seen[0]["system"] == "be brief" and seen[0]["tools"][0]["input_schema"] == {"type": "object"}
    assert p.last_usage == {"in": 10, "out": 5}


def test_deep_think_prefix():
    from nexus.core.orchestrator import split_deep_think

    assert split_deep_think("think hard about why my build fails") == ("why my build fails", True)
    assert split_deep_think("Take your time: plan my week") == ("plan my week", True)
    assert split_deep_think("I think hard drives are slow") == ("I think hard drives are slow", False)
    assert split_deep_think("think") == ("think", False)
