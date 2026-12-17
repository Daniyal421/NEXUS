
import asyncio

from nexus.tools.executor import ToolExecutor
from nexus.tools.registry import Tool, ToolRegistry
from nexus.tools.system import get_system_status


async def main() -> None:
    registry = ToolRegistry()

    registry.register(
        Tool(
            name="system_status",
            description="Read basic system information.",
            handler=get_system_status,
            permission="safe",
        )
    )

    executor = ToolExecutor(registry)

    print("Available tools:")
    for tool in registry.list_tools():
        print(tool)

    print("\nSystem status:")
    result = await executor.execute("system_status")
    for key, value in result.items():
        print(f"{key}: {value}")


if __name__ == "__main__":
    asyncio.run(main())
