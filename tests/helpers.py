"""Shared test doubles: scripted inference provider and a Services factory."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from nexus.ai.model_manager import ModelManager
from nexus.ai.provider import ChatChunk, ChatMessage, GenerationOptions, ModelInfo, ToolCall
from nexus.app.services import Services
from nexus.core.config import load_config
from nexus.core.event_bus import EventBus
from nexus.core.state import StateManager
from nexus.core.tasks import TaskManager
from nexus.memory.manager import MemoryManager
from nexus.memory.store import Store
from nexus.security.approval import ApprovalBroker
from nexus.security.audit import AuditLog
from nexus.security.policy import PolicyEngine


class FakeProvider:
    """Replays scripted responses. Each script item is a str (text reply) or a
    list of ToolCall (tool request), or an Exception to raise."""

    name = "fake"

    def __init__(self, script: list[Any] | None = None, models: list[str] | None = None) -> None:
        self.script = list(script or [])
        self.calls: list[dict[str, Any]] = []
        self.models = models or ["qwen3:1.7b", "nomic-embed-text:latest"]
        self.unloaded: list[str] = []
        self.delay = 0.0

    async def list_models(self) -> list[ModelInfo]:
        return [ModelInfo(m) for m in self.models]

    async def model_info(self, model: str) -> ModelInfo:
        caps = {"embedding"} if "embed" in model else {"completion", "tools"}
        return ModelInfo(model, capabilities=frozenset(caps))

    async def stream_chat(self, model: str, messages: list[ChatMessage], *, tools=None, options: GenerationOptions | None = None) -> AsyncIterator[ChatChunk]:
        self.calls.append({"model": model, "messages": list(messages), "tools": tools, "options": options})
        if self.delay:
            await asyncio.sleep(self.delay)
        item = self.script.pop(0) if self.script else "ok"
        if isinstance(item, Exception):
            raise item
        if isinstance(item, list):
            yield ChatChunk(tool_calls=item)
            yield ChatChunk(done=True)
            return
        for word in str(item).split(" "):
            yield ChatChunk(text=word + " ")
        yield ChatChunk(done=True, stats={"eval_count": 3})

    async def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        # Deterministic bag-of-letters vectors: similar texts → similar vectors.
        out = []
        for t in texts:
            v = [0.0] * 32
            for w in t.lower().split():
                v[hash(w) % 32] += 1.0
            out.append(v)
        return out

    async def loaded_models(self):
        return []

    async def unload(self, model: str) -> None:
        self.unloaded.append(model)

    async def close(self) -> None:
        pass


def make_services(provider: FakeProvider | None = None, **config_overrides: Any) -> Services:
    config = load_config()
    # scripted fake models would have their replies eaten by the mishearing pass
    config_overrides = {"voice__fix_mishearings": False, **config_overrides}
    for dotted, value in config_overrides.items():
        obj = config
        parts = dotted.split("__")
        for p in parts[:-1]:
            obj = getattr(obj, p)
        setattr(obj, parts[-1], value)
    config.paths.ensure()
    bus = EventBus()
    store = Store(":memory:")
    provider = provider or FakeProvider()
    models = ModelManager(provider, config.ai)
    services = Services(
        config=config, bus=bus, state=StateManager(bus),
        policy=PolicyEngine(config.security, config.tools.disabled),
        approvals=ApprovalBroker(bus, timeout=2), audit=AuditLog(config.paths.audit_log),
        store=store, provider=provider, models=models, tasks=TaskManager(store, bus),
        memory=MemoryManager(store, config.memory, bus, models),
    )
    services.memory.follow_mode(services)
    return services


def call(name: str, **arguments: Any) -> ToolCall:
    return ToolCall(name, arguments)
