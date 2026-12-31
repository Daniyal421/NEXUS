"""Offline mode: nothing that needs the internet is offered, run or sent."""
from __future__ import annotations

import asyncio

import pytest

from nexus.core import offline


@pytest.fixture
def offline_on():
    offline.set_offline(True)
    yield
    offline.set_offline(False)


def test_online_tools_are_hidden_and_refused(offline_on):
    from nexus.ai.provider import ToolCall
    from nexus.tools.builtin import build_registry
    from nexus.tools.executor import ToolExecutor
    from tests.helpers import make_services

    s = make_services()
    reg = build_registry([])
    names = {t.name for t in reg.available(s, set())}
    assert not names & offline.ONLINE_TOOLS
    assert "calculate" in names and "memory_library" not in offline.ONLINE_TOOLS
    ex = ToolExecutor(reg, s)
    from nexus.tools.base import ToolContext

    res = asyncio.run(ex.execute(ToolCall(name="search_web", arguments={"query": "x"}), ToolContext(services=s)))
    assert not res.ok and "offline" in (res.error or res.summary)


def test_cloud_models_are_refused(offline_on, tmp_path):
    from nexus.ai.provider import ChatMessage, ProviderError
    from nexus.ai.router import RouterProvider
    from nexus.core.config import load_config

    cfg = load_config().ai
    cfg.cloud = {"openai": {"base_url": "https://api.example.com/v1", "models": ["gpt-x"], "key": "openai"}}
    router = RouterProvider(object(), cfg, tmp_path / "usage.json")

    async def go():
        async for _ in router.stream_chat("openai/gpt-x", [ChatMessage(role="user", content="hi")]):
            pass

    with pytest.raises(ProviderError, match="offline"):
        asyncio.run(go())


def test_elevenlabs_gives_way_to_the_local_voice(offline_on, monkeypatch):
    import dataclasses

    from nexus.core.config import load_config
    from nexus.voice import tts

    monkeypatch.setattr(tts, "elevenlabs_key", lambda: "k" * 40)
    cfg = dataclasses.replace(load_config().voice.tts, engine="elevenlabs", local_fallback="piper")
    assert not isinstance(tts.make_tts(cfg), tts.ElevenLabsTTS)
