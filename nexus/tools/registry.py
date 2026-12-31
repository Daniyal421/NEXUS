"""Tool registry and plugin discovery."""

from __future__ import annotations

from nexus.core import offline

import importlib.metadata
import importlib.util
import inspect
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from nexus.tools.base import Tool

if TYPE_CHECKING:
    from nexus.app.services import Services

log = logging.getLogger("nexus.tools")


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        if not getattr(tool, "name", "") or not tool.name.isidentifier():
            raise ValueError(f"Invalid tool name: {tool!r}")
        if tool.name in self._tools:
            raise ValueError(f"Tool already registered: {tool.name}")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def all(self) -> list[Tool]:
        return list(self._tools.values())

    def __contains__(self, name: str) -> bool:
        return name in self._tools

    def available(self, services: "Services", disabled: set[str] | None = None) -> list[Tool]:
        out = []
        for tool in self._tools.values():
            if disabled and tool.name in disabled:
                continue
            if offline.blocked(tool.name):
                continue
            ok, _ = tool.available(services)
            if ok:
                out.append(tool)
        return out

    def schemas(self, services: "Services", disabled: set[str] | None = None) -> list[dict[str, Any]]:
        return [t.schema() for t in self.available(services, disabled)]

    def register_module(self, module: Any) -> int:
        count = 0
        for _, obj in inspect.getmembers(module, inspect.isclass):
            if issubclass(obj, Tool) and obj is not Tool and not inspect.isabstract(obj) and obj.__module__ == module.__name__:
                self.register(obj())
                count += 1
        return count

    def load_plugins(self, paths: list[str]) -> list[str]:
        """Load explicitly configured plugin files and ``nexus.tools`` entry points."""
        loaded: list[str] = []
        for ep in importlib.metadata.entry_points(group="nexus.tools"):
            try:
                self.register_module(ep.load())
                loaded.append(ep.name)
            except Exception:
                log.exception("Plugin entry point %s failed", ep.name)
        for raw in paths:
            directory = Path(raw).expanduser()
            for file in sorted(directory.glob("*.py")) if directory.is_dir() else []:
                try:
                    spec = importlib.util.spec_from_file_location(f"nexus_plugin_{file.stem}", file)
                    assert spec and spec.loader
                    module = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(module)
                    self.register_module(module)
                    loaded.append(str(file))
                except Exception:
                    log.exception("Plugin %s failed to load", file)
        return loaded
