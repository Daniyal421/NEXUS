
from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True, slots=True)
class Tool:
    name: str
    description: str
    handler: Callable[..., Any]
    permission: str = "safe"


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"Tool already registered: {tool.name}")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool:
        try:
            return self._tools[name]
        except KeyError as exc:
            raise KeyError(f"Unknown tool: {name}") from exc

    def list_tools(self) -> list[dict[str, str]]:
        return [
            {
                "name": tool.name,
                "description": tool.description,
                "permission": tool.permission,
            }
            for tool in self._tools.values()
        ]
