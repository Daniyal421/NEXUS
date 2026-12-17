"""Ollama HTTP provider (local by default)."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from typing import Any

import httpx

from nexus.ai.provider import (
    ChatChunk,
    ChatMessage,
    GenerationOptions,
    LoadedModel,
    ModelInfo,
    ModelUnavailableError,
    ProviderError,
    ToolCall,
)

log = logging.getLogger("nexus.ai.ollama")


def _message_to_wire(m: ChatMessage) -> dict[str, Any]:
    wire: dict[str, Any] = {"role": m.role, "content": m.content}
    if m.tool_calls:
        wire["tool_calls"] = [
            {"function": {"name": c.name, "arguments": c.arguments}} for c in m.tool_calls
        ]
    if m.tool_name:
        wire["tool_name"] = m.tool_name
    if m.images:
        wire["images"] = m.images
    return wire


def _parse_tool_calls(message: dict[str, Any]) -> list[ToolCall]:
    calls = []
    for i, raw in enumerate(message.get("tool_calls") or []):
        fn = raw.get("function") or {}
        args = fn.get("arguments") or {}
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                args = {"__raw__": args}
        if not isinstance(args, dict):
            args = {"__raw__": args}
        calls.append(ToolCall(name=str(fn.get("name", "")), arguments=args, id=raw.get("id") or f"call_{i}"))
    return calls


class OllamaProvider:
    name = "ollama"

    def __init__(self, base_url: str = "http://127.0.0.1:11434", timeout: float = 120.0) -> None:
        self.base_url = base_url.rstrip("/")
        self._client = httpx.AsyncClient(
            base_url=self.base_url, timeout=httpx.Timeout(timeout, connect=5.0)
        )
        self._info_cache: dict[str, ModelInfo] = {}

    async def close(self) -> None:
        await self._client.aclose()

    async def _request(self, method: str, path: str, **kw: Any) -> Any:
        try:
            response = await self._client.request(method, path, **kw)
        except httpx.HTTPError as exc:
            raise ProviderError(f"Ollama unreachable at {self.base_url}: {exc.__class__.__name__}") from exc
        if response.status_code == 404:
            raise ModelUnavailableError(response.text[:300])
        if response.status_code >= 400:
            raise ProviderError(f"Ollama HTTP {response.status_code}: {response.text[:300]}")
        return response.json() if response.content else {}

    async def list_models(self) -> list[ModelInfo]:
        data = await self._request("GET", "/api/tags")
        out = []
        for m in data.get("models", []):
            details = m.get("details") or {}
            out.append(
                ModelInfo(
                    name=m["name"],
                    size_bytes=int(m.get("size", 0)),
                    family=details.get("family", ""),
                    parameter_size=details.get("parameter_size", ""),
                    quantization=details.get("quantization_level", ""),
                )
            )
        return out

    async def model_info(self, model: str) -> ModelInfo:
        if model in self._info_cache:
            return self._info_cache[model]
        data = await self._request("POST", "/api/show", json={"model": model})
        details = data.get("details") or {}
        ctx = 0
        for key, value in (data.get("model_info") or {}).items():
            if key.endswith(".context_length"):
                ctx = int(value)
        info = ModelInfo(
            name=model,
            family=details.get("family", ""),
            parameter_size=details.get("parameter_size", ""),
            quantization=details.get("quantization_level", ""),
            capabilities=frozenset(data.get("capabilities") or []),
            context_length=ctx,
        )
        self._info_cache[model] = info
        return info

    async def stream_chat(
        self,
        model: str,
        messages: list[ChatMessage],
        *,
        tools: list[dict[str, Any]] | None = None,
        options: GenerationOptions | None = None,
    ) -> AsyncIterator[ChatChunk]:
        opts = options or GenerationOptions()
        payload: dict[str, Any] = {
            "model": model,
            "messages": [_message_to_wire(m) for m in messages],
            "stream": True,
            "keep_alive": opts.keep_alive,
            "options": {
                "temperature": opts.temperature,
                "top_p": opts.top_p,
                "num_ctx": opts.context_window,
                "num_predict": opts.max_output_tokens,
            },
        }
        if tools:
            payload["tools"] = tools
        if opts.json_format:
            payload["format"] = "json"
        try:
            info = await self.model_info(model)
            if "thinking" in info.capabilities:
                payload["think"] = opts.think
        except ModelUnavailableError:
            raise ModelUnavailableError(f"model {model!r} is not installed in Ollama") from None

        try:
            async with self._client.stream("POST", "/api/chat", json=payload) as response:
                if response.status_code >= 400:
                    body = (await response.aread()).decode(errors="replace")
                    if response.status_code == 404:
                        raise ModelUnavailableError(body[:300])
                    raise ProviderError(f"Ollama HTTP {response.status_code}: {body[:300]}")
                async for line in response.aiter_lines():
                    if not line:
                        continue
                    try:
                        data = json.loads(line)
                    except json.JSONDecodeError as exc:
                        raise ProviderError("Ollama returned invalid JSON") from exc
                    if "error" in data:
                        raise ProviderError(str(data["error"]))
                    message = data.get("message") or {}
                    chunk = ChatChunk(
                        text=message.get("content", "") or "",
                        tool_calls=_parse_tool_calls(message),
                        done=bool(data.get("done")),
                    )
                    if chunk.done:
                        chunk.stats = {
                            k: data.get(k)
                            for k in ("total_duration", "load_duration", "prompt_eval_count",
                                      "prompt_eval_duration", "eval_count", "eval_duration")
                        }
                    yield chunk
                    if chunk.done:
                        return
        except httpx.HTTPError as exc:
            raise ProviderError(f"Lost connection to Ollama: {exc.__class__.__name__}") from exc

    async def embed(self, model: str, texts: list[str], *, cpu: bool = False) -> list[list[float]]:
        body: dict = {"model": model, "input": texts}
        if cpu:
            body["options"] = {"num_gpu": 0}  # stay off the GPU: never evict the chat model
        data = await self._request("POST", "/api/embed", json=body)
        return data.get("embeddings", [])

    async def loaded_models(self) -> list[LoadedModel]:
        data = await self._request("GET", "/api/ps")
        return [
            LoadedModel(m["name"], int(m.get("size_vram", 0)), int(m.get("size", 0)))
            for m in data.get("models", [])
        ]

    async def unload(self, model: str) -> None:
        await self._request("POST", "/api/generate", json={"model": model, "keep_alive": 0})
