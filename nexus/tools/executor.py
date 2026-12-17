
import asyncio
import inspect
from typing import Any

from nexus.core.permissions import PermissionLevel, is_action_allowed
from nexus.tools.registry import ToolRegistry


class ToolExecutionError(RuntimeError):
    pass


class ToolExecutor:
    def __init__(self, registry: ToolRegistry) -> None:
        self.registry = registry

    async def execute(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        confirmed: bool = False,
    ) -> Any:
        tool = self.registry.get(name)

        try:
            permission = PermissionLevel(tool.permission)
        except ValueError as exc:
            raise ToolExecutionError(
                f"Invalid permission for tool: {name}"
            ) from exc

        if not is_action_allowed(permission, confirmed=confirmed):
            raise ToolExecutionError(
                f"Tool '{name}' requires approval or is blocked."
            )

        handler = tool.handler
        arguments = arguments or {}

        try:
            if inspect.iscoroutinefunction(handler):
                result = await handler(**arguments)
            else:
                result = await asyncio.to_thread(handler, **arguments)
        except Exception as exc:
            raise ToolExecutionError(
                f"Tool '{name}' failed: {exc}"
            ) from exc

        return result
