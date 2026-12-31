"""Model selection, capability checks, hot switching and VRAM-aware unloading."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from nexus.ai.provider import (
    GenerationOptions,
    InferenceProvider,
    ModelInfo,
    ModelUnavailableError,
    ProviderError,
)
from nexus.core.config import AIConfig

log = logging.getLogger("nexus.ai.models")

EMBED_CANDIDATES = ("nomic-embed-text", "mxbai-embed-large", "all-minilm")
VISION_CANDIDATES = ("gemma3:4b", "qwen2.5vl:3b", "moondream", "llava")


@dataclass(slots=True)
class ModelStatus:
    active: str
    available: bool
    supports_tools: bool
    detail: str


class ModelManager:
    def __init__(self, provider: InferenceProvider, config: AIConfig) -> None:
        self.provider = provider
        self.config = config
        self.active = config.model
        self._installed: list[ModelInfo] = []

    def options(self, **overrides: object) -> GenerationOptions:
        c = self.config
        opts = GenerationOptions(
            temperature=c.temperature,
            top_p=c.top_p,
            context_window=c.context_window,
            max_output_tokens=c.max_output_tokens,
            think=c.think,
            keep_alive=c.keep_alive,
        )
        for key, value in overrides.items():
            setattr(opts, key, value)
        return opts

    async def refresh(self) -> list[ModelInfo]:
        self._installed = await self.provider.list_models()
        return self._installed

    def installed_names(self) -> list[str]:
        return [m.name for m in self._installed]

    def _resolve(self, name: str) -> str | None:
        split = getattr(self.provider, "split", None)
        if split and split(name):
            return name  # a configured cloud model: nothing to install
        names = self.installed_names()
        if name in names:
            return name
        if f"{name}:latest" in names:
            return f"{name}:latest"
        return None

    async def status(self) -> ModelStatus:
        try:
            await self.refresh()
        except ProviderError as exc:
            return ModelStatus(self.active, False, False, str(exc))
        if not self._resolve(self.active):
            return ModelStatus(self.active, False, False, f"{self.active} is not installed")
        info = await self.provider.model_info(self.active)
        return ModelStatus(self.active, True, info.supports_tools, ", ".join(sorted(info.capabilities)))

    async def switch(self, name: str) -> ModelInfo:
        """Change the active chat model without restarting NEXUS."""
        await self.refresh()
        resolved = self._resolve(name)
        if not resolved:
            raise ModelUnavailableError(f"{name} is not installed (have: {', '.join(self.installed_names())})")
        info = await self.provider.model_info(resolved)
        previous, self.active = self.active, resolved
        if previous != resolved:
            try:
                await self.provider.unload(previous)  # free VRAM on a 4 GB card
            except ProviderError:
                pass
        log.info("Active model: %s → %s", previous, resolved)
        return info

    async def find_capable(self, capability: str, preferred: tuple[str, ...] = ()) -> str | None:
        if not self._installed:
            try:
                await self.refresh()
            except ProviderError:
                return None
        for name in preferred:
            resolved = self._resolve(name)
            if resolved:
                return resolved
        for m in self._installed:
            try:
                if capability in (await self.provider.model_info(m.name)).capabilities:
                    return m.name
            except ProviderError:
                continue
        return None

    async def embedding_model(self) -> str | None:
        return await self.find_capable("embedding", EMBED_CANDIDATES)

    async def vision_model(self, configured: str = "") -> str | None:
        prefs = ((configured,) if configured else ()) + VISION_CANDIDATES
        return await self.find_capable("vision", prefs)
