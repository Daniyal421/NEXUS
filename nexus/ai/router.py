"""Routes each model call to Ollama (the default) or an optional cloud provider.

A model named ``<provider>/<model>`` where ``<provider>`` is configured under ``[ai.cloud]`` goes
to that provider; every other name goes to Ollama, exactly as before. Cloud calls are counted
against ``ai.cloud_monthly_limit_usd`` and announced (``on_cloud``) so the UI can show that the
request left the computer. Embeddings always stay local.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

from nexus.ai.cloud_provider import CloudProvider, CloudSpec
from nexus.ai.provider import ChatChunk, ChatMessage, GenerationOptions, LoadedModel, ModelInfo, ProviderError

log = logging.getLogger("nexus.ai.router")

CLOUD_CAPS = frozenset({"completion", "tools", "vision"})


class CloudLimitReached(ProviderError):
    pass


class Usage:
    """This month's cloud spending, kept in the state directory (no prompts, only counts)."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> dict[str, Any]:
        month = time.strftime("%Y-%m")
        try:
            data = json.loads(self.path.read_text())
        except (OSError, json.JSONDecodeError):
            data = {}
        if data.get("month") != month:
            data = {"month": month, "usd": 0.0, "tokens_in": 0, "tokens_out": 0, "calls": 0, "by_model": {}}
        return data

    def add(self, model: str, tokens_in: int, tokens_out: int, usd: float) -> dict[str, Any]:
        data = self.load()
        data["usd"] = round(data["usd"] + usd, 6)
        data["tokens_in"] += tokens_in
        data["tokens_out"] += tokens_out
        data["calls"] += 1
        m = data["by_model"].setdefault(model, {"usd": 0.0, "calls": 0})
        m["usd"] = round(m["usd"] + usd, 6)
        m["calls"] += 1
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(data, indent=1))
        except OSError as exc:
            log.warning("Couldn't save cloud usage: %s", exc)
        return data


class RouterProvider:
    name = "router"

    def __init__(self, local: Any, ai_config: Any, usage_path: Path,
                 on_cloud: Callable[[dict[str, Any]], None] | None = None,
                 key_reader: Callable[[str], str] | None = None) -> None:
        from nexus.security.keys import read_key

        self.local = local
        self.config = ai_config
        self.usage = Usage(usage_path)
        self.on_cloud = on_cloud
        self._read_key = key_reader or read_key
        self._clouds: dict[str, CloudProvider] = {}

    # ── which provider ───────────────────────────────────────────────────
    def specs(self) -> dict[str, CloudSpec]:
        return {name: CloudSpec.from_config(name, raw or {}) for name, raw in (self.config.cloud or {}).items()}

    def split(self, model: str) -> tuple[CloudSpec, str] | None:
        if "/" not in model:
            return None
        prefix, rest = model.split("/", 1)
        spec = self.specs().get(prefix)
        return (spec, rest) if spec else None

    def is_cloud(self, model: str) -> bool:
        hit = self.split(model)
        return bool(hit and not hit[0].local)

    def _cloud(self, spec: CloudSpec) -> CloudProvider:
        p = self._clouds.get(spec.name)
        if p is None or p.spec != spec:
            key = self._read_key(spec.key)
            if not key and not spec.local:
                raise ProviderError(f"No API key for {spec.name}: put it in ~/.config/nexus/secrets/{spec.key}.key")
            p = self._clouds[spec.name] = CloudProvider(spec, key, self.config.timeout_seconds)
        return p

    # ── protocol ─────────────────────────────────────────────────────────
    async def list_models(self) -> list[ModelInfo]:
        models = await self.local.list_models()
        from nexus.core import offline

        for spec in self.specs().values():
            if offline.offline() and not spec.local:
                continue
            models += [ModelInfo(name=f"{spec.name}/{m}", family=spec.name, capabilities=CLOUD_CAPS) for m in spec.models]
        return models

    async def model_info(self, model: str) -> ModelInfo:
        if self.split(model):
            return ModelInfo(name=model, family=self.split(model)[0].name, capabilities=CLOUD_CAPS)
        return await self.local.model_info(model)

    async def stream_chat(self, model: str, messages: list[ChatMessage], *, tools: list[dict[str, Any]] | None = None,
                          options: GenerationOptions | None = None) -> AsyncIterator[ChatChunk]:
        hit = self.split(model)
        if not hit:
            async for chunk in self.local.stream_chat(model, messages, tools=tools, options=options):
                yield chunk
            return
        spec, name = hit
        from nexus.core import offline

        if not spec.local and offline.offline():
            raise ProviderError(f"{model} is a cloud model and {offline.REASON}. Pick a local model.")
        if not spec.local:
            spent = self.usage.load()["usd"]
            limit = float(self.config.cloud_monthly_limit_usd)
            if limit >= 0 and spent >= limit:
                raise CloudLimitReached(f"This month's cloud limit (${limit:.2f}) is used up (${spent:.2f}); "
                                        "raise ai.cloud_monthly_limit_usd or wait for next month.")
            if self.on_cloud:
                self.on_cloud({"provider": spec.name, "model": name, "phase": "sending"})
        provider = self._cloud(spec)
        async for chunk in provider.stream_chat(name, messages, tools=tools, options=options):
            if chunk.done and not spec.local:
                u = provider.last_usage
                usd = (u.get("in", 0) * spec.price_in + u.get("out", 0) * spec.price_out) / 1e6
                data = self.usage.add(model, u.get("in", 0), u.get("out", 0), usd)
                chunk.stats = {**chunk.stats, "usd": round(usd, 6), "month_usd": data["usd"]}
                if self.on_cloud:
                    self.on_cloud({"provider": spec.name, "model": name, "phase": "done", "usd": usd, "month_usd": data["usd"]})
            yield chunk

    async def embed(self, model: str, texts: list[str], **kw: Any) -> list[list[float]]:
        return await self.local.embed(model, texts, **kw)

    async def loaded_models(self) -> list[LoadedModel]:
        return await self.local.loaded_models()

    async def unload(self, model: str) -> None:
        if not self.split(model):
            await self.local.unload(model)

    async def close(self) -> None:
        for p in self._clouds.values():
            await p.close()
        await self.local.close()
