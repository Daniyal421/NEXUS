import asyncio

from nexus.tools.applications import open_application
from nexus.tools.executor import ToolExecutor
from nexus.tools.registry import Tool, ToolRegistry


async def main() -> None:
    registry = ToolRegistry()

    registry.register(
        Tool(
            name="open_application",
            description=(
                "Open an installed application from the approved "
                "application list."
            ),
            handler=open_application,
            permission="safe",
        )
    )

    executor = ToolExecutor(registry)

    print("Approved applications:")
    for name in ("zen", "firefox", "terminal", "files"):
        print(f"  {name}")

    choice = input("\nWhich application should NEXUS open? ").strip()

    try:
        result = await executor.execute(
            "open_application",
            {"name": choice},
        )
        print(f"\nResult: {result}")
    except Exception as exc:
        print(f"\nLaunch failed: {exc}")


if __name__ == "__main__":
    asyncio.run(main())
