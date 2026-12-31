"""Provider-neutral types and the inference provider protocol."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


class ProviderError(RuntimeError):
    """The inference backend failed or is unreachable."""


class ModelUnavailableError(ProviderError):
    pass


@dataclass(slots=True)
class ToolCall:
    name: str
    arguments: dict[str, Any]
    id: str = ""


@dataclass(slots=True)
class ChatMessage:
    role: str  # system | user | assistant | tool
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_name: str | None = None
    images: list[str] = field(default_factory=list)  # base64 PNG/JPEG
    tool_call_id: str = ""  # which call a "tool" message answers (cloud APIs need it)


@dataclass(slots=True)
class ChatChunk:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    done: bool = False
    stats: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class GenerationOptions:
    temperature: float = 0.6
    top_p: float = 0.95
    context_window: int = 8192
    max_output_tokens: int = 1024
    think: bool = False
    keep_alive: str = "10m"
    json_format: bool = False


@dataclass(slots=True)
class ModelInfo:
    name: str
    size_bytes: int = 0
    family: str = ""
    parameter_size: str = ""
    quantization: str = ""
    capabilities: frozenset[str] = frozenset()
    context_length: int = 0

    @property
    def supports_tools(self) -> bool:
        return "tools" in self.capabilities

    @property
    def supports_vision(self) -> bool:
        return "vision" in self.capabilities

    @property
    def supports_embedding(self) -> bool:
        return "embedding" in self.capabilities


@dataclass(slots=True)
class LoadedModel:
    name: str
    vram_bytes: int
    size_bytes: int


@runtime_checkable
class InferenceProvider(Protocol):
    name: str

    async def list_models(self) -> list[ModelInfo]: ...

    async def model_info(self, model: str) -> ModelInfo: ...

    def stream_chat(
        self,
        model: str,
        messages: list[ChatMessage],
        *,
        tools: list[dict[str, Any]] | None = None,
        options: GenerationOptions | None = None,
    ) -> AsyncIterator[ChatChunk]: ...

    async def embed(self, model: str, texts: list[str]) -> list[list[float]]: ...

    async def loaded_models(self) -> list[LoadedModel]: ...

    async def unload(self, model: str) -> None: ...

    async def close(self) -> None: ...


async def collect(stream: AsyncIterator[ChatChunk]) -> ChatChunk:
    """Drain a stream into one chunk (text joined, tool calls merged)."""
    text: list[str] = []
    calls: list[ToolCall] = []
    stats: dict[str, Any] = {}
    async for chunk in stream:
        text.append(chunk.text)
        calls.extend(chunk.tool_calls)
        if chunk.done:
            stats = chunk.stats
    return ChatChunk("".join(text), calls, True, stats)
