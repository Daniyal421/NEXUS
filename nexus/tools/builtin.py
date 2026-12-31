"""Registers every built-in tool module."""

from __future__ import annotations

import importlib

from nexus.tools.registry import ToolRegistry

MODULES = [
    "nexus.tools.desktop",
    "nexus.tools.browser",
    "nexus.tools.music_tools",
    "nexus.tools.games",
    "nexus.tools.phone",
    "nexus.tools.filesystem",
    "nexus.tools.library_tools",
    "nexus.tools.away_tools",
    "nexus.tools.homelab_tools",
    "nexus.tools.naming_tools",
    "nexus.tools.system",
    "nexus.tools.terminal",
    "nexus.tools.coding",
    "nexus.tools.companion_tools",
    "nexus.tools.devices",
    "nexus.tools.development",
    "nexus.tools.web",
    "nexus.tools.memory_tools",
    "nexus.tools.vision_tools",
    "nexus.tools.automation_tools",
    "nexus.tools.productivity",
    "nexus.tools.sandbox",
    "nexus.tools.chess",
    "nexus.tools.clipping",
    "nexus.tools.cards",
    "nexus.tools.agent_tools",
]


def build_registry(plugin_paths: list[str] | None = None) -> ToolRegistry:
    registry = ToolRegistry()
    for name in MODULES:
        try:
            module = importlib.import_module(name)
        except ModuleNotFoundError as exc:
            if exc.name == name:
                continue  # module not built yet
            raise
        registry.register_module(module)
    registry.load_plugins(plugin_paths or [])
    return registry
