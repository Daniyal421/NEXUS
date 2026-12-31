"""Optional cloud models: OpenAI-compatible APIs and Anthropic.

Nothing here is used unless you add a provider under ``[ai.cloud.<name>]`` and give it a key
(``~/.config/nexus/secrets/<name>.key``). OpenAI-compatible covers OpenRouter, Moonshot (Kimi),
OpenAI, Groq, Together, and local servers like LM Studio, llama.cpp and vLLM.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import httpx

from nexus.ai.provider import ChatChunk, ChatMessage, GenerationOptions, ProviderError, ToolCall

log = logging.getLogger("nexus.ai.cloud")

DEFAULT_URLS = {
    "openai": "https://api.openai.com/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "moonshot": "https://api.moonshot.ai/v1",
    "anthropic": "https://api.anthropic.com/v1",
}


@dataclass(slots=True)
class CloudSpec:
    name: str
    kind: str = "openai"  # openai (any OpenAI-compatible server) | anthropic
    base_url: str = ""
    key: str = ""  # secrets file / keyring name; default = the provider's name
    models: list[str] = field(default_factory=list)
    price_in: float = 0.0  # US$ per million input tokens (for the spending limit)
    price_out: float = 0.0
    local: bool = False  # a server on this machine/LAN: no cloud warning, no spending

    @classmethod
    def from_config(cls, name: str, raw: dict[str, Any]) -> "CloudSpec":
        kind = str(raw.get("kind") or ("anthropic" if name == "anthropic" else "openai"))
        return cls(name=name, kind=kind, base_url=str(raw.get("base_url") or DEFAULT_URLS.get(name, DEFAULT_URLS.get(kind, ""))),
                   key=str(raw.get("key") or name), models=[str(m) for m in raw.get("models") or []],
                   price_in=float(raw.get("price_in") or 0), price_out=float(raw.get("price_out") or 0),
                   local=bool(raw.get("local", False)))


def _b64_image_url(img: str) -> str:
    return img if img.startswith("data:") else f"data:image/png;base64,{img}"


def _openai_messages(messages: list[ChatMessage]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in messages:
        if m.role == "tool":
            out.append({"role": "tool", "tool_call_id": m.tool_call_id or m.tool_name or "call", "content": m.content})
            continue
        wire: dict[str, Any] = {"role": m.role}
        if m.images:
            wire["content"] = [{"type": "text", "text": m.content}] + [
                {"type": "image_url", "image_url": {"url": _b64_image_url(i)}} for i in m.images]
        else:
            wire["content"] = m.content
        if m.tool_calls:
            wire["tool_calls"] = [{"id": c.id or f"call_{i}", "type": "function",
                                   "function": {"name": c.name, "arguments": json.dumps(c.arguments)}}
                                  for i, c in enumerate(m.tool_calls)]
        out.append(wire)
    return out


class CloudProvider:
    """One configured provider. ``usage`` gets {"in": tokens, "out": tokens} after each call."""

    def __init__(self, spec: CloudSpec, api_key: str, timeout: float = 120.0) -> None:
        self.spec = spec
        self.name = spec.name
        self._key = api_key
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10.0))
        self.last_usage: dict[str, int] = {}

    async def close(self) -> None:
        await self._client.aclose()

    def _headers(self) -> dict[str, str]:
        if self.spec.kind == "anthropic":
            return {"x-api-key": self._key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
        h = {"content-type": "application/json"}
        if self._key:
            h["authorization"] = f"Bearer {self._key}"
        return h

    async def stream_chat(self, model: str, messages: list[ChatMessage], *, tools: list[dict[str, Any]] | None = None,
                          options: GenerationOptions | None = None) -> AsyncIterator[ChatChunk]:
        opts = options or GenerationOptions()
        self.last_usage = {}
        if self.spec.kind == "anthropic":
            yield await self._anthropic(model, messages, tools, opts)
            return
        payload: dict[str, Any] = {"model": model, "messages": _openai_messages(messages), "stream": True,
                                   "temperature": opts.temperature, "top_p": opts.top_p,
                                   "max_tokens": opts.max_output_tokens, "stream_options": {"include_usage": True}}
        if tools:
            payload["tools"] = tools
        if opts.json_format:
            payload["response_format"] = {"type": "json_object"}
        url = self.spec.base_url.rstrip("/") + "/chat/completions"
        pending: dict[int, dict[str, Any]] = {}
        try:
            async with self._client.stream("POST", url, json=payload, headers=self._headers()) as r:
                if r.status_code >= 400:
                    body = (await r.aread()).decode(errors="replace")
                    raise ProviderError(f"{self.name} HTTP {r.status_code}: {body[:300]}")
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        msg = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if msg.get("usage"):
                        u = msg["usage"]
                        self.last_usage = {"in": int(u.get("prompt_tokens") or 0), "out": int(u.get("completion_tokens") or 0)}
                    for choice in msg.get("choices") or []:
                        delta = choice.get("delta") or {}
                        for tc in delta.get("tool_calls") or []:
                            slot = pending.setdefault(int(tc.get("index", 0)), {"id": "", "name": "", "args": ""})
                            slot["id"] = tc.get("id") or slot["id"]
                            fn = tc.get("function") or {}
                            slot["name"] += fn.get("name") or ""
                            slot["args"] += fn.get("arguments") or ""
                        if delta.get("content"):
                            yield ChatChunk(text=delta["content"])
        except httpx.HTTPError as exc:
            raise ProviderError(f"{self.name} unreachable: {exc.__class__.__name__}") from exc
        calls = []
        for i in sorted(pending):
            slot = pending[i]
            try:
                args = json.loads(slot["args"] or "{}")
            except json.JSONDecodeError:
                args = {"__raw__": slot["args"]}
            calls.append(ToolCall(slot["name"], args if isinstance(args, dict) else {"__raw__": args}, slot["id"] or f"call_{i}"))
        yield ChatChunk(tool_calls=calls, done=True, stats={"cloud": self.name, **self.last_usage})

    async def _anthropic(self, model: str, messages: list[ChatMessage], tools: list[dict[str, Any]] | None,
                         opts: GenerationOptions) -> ChatChunk:
        system = "\n\n".join(m.content for m in messages if m.role == "system")
        wire: list[dict[str, Any]] = []
        for m in messages:
            if m.role == "system":
                continue
            if m.role == "tool":
                block = {"type": "tool_result", "tool_use_id": m.tool_call_id or "call", "content": m.content}
                if wire and wire[-1]["role"] == "user" and isinstance(wire[-1]["content"], list):
                    wire[-1]["content"].append(block)
                else:
                    wire.append({"role": "user", "content": [block]})
                continue
            content: list[dict[str, Any]] = [{"type": "text", "text": m.content}] if m.content else []
            for img in m.images:
                content.append({"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": img.split(",")[-1]}})
            for i, c in enumerate(m.tool_calls):
                content.append({"type": "tool_use", "id": c.id or f"call_{i}", "name": c.name, "input": c.arguments})
            wire.append({"role": "assistant" if m.role == "assistant" else "user", "content": content or [{"type": "text", "text": "…"}]})
        payload: dict[str, Any] = {"model": model, "max_tokens": opts.max_output_tokens, "messages": wire,
                                   "temperature": min(1.0, opts.temperature)}
        if system:
            payload["system"] = system
        if tools:
            payload["tools"] = [{"name": t["function"]["name"], "description": t["function"].get("description", ""),
                                 "input_schema": t["function"].get("parameters") or {"type": "object"}} for t in tools]
        try:
            r = await self._client.post(self.spec.base_url.rstrip("/") + "/messages", json=payload, headers=self._headers())
        except httpx.HTTPError as exc:
            raise ProviderError(f"{self.name} unreachable: {exc.__class__.__name__}") from exc
        if r.status_code >= 400:
            raise ProviderError(f"{self.name} HTTP {r.status_code}: {r.text[:300]}")
        data = r.json()
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        calls = [ToolCall(b["name"], b.get("input") or {}, b.get("id", "")) for b in data.get("content", []) if b.get("type") == "tool_use"]
        u = data.get("usage") or {}
        self.last_usage = {"in": int(u.get("input_tokens") or 0), "out": int(u.get("output_tokens") or 0)}
        return ChatChunk(text=text, tool_calls=calls, done=True, stats={"cloud": self.name, **self.last_usage})
