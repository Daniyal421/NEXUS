
import asyncio

from nexus.brain.assistant import NexusAssistant
from nexus.brain.tool_agent import ToolAgent
from nexus.tools.applications import (
    close_application,
    get_running_applications,
    open_application,
)
from nexus.tools.executor import ToolExecutor
from nexus.tools.registry import Tool, ToolRegistry
from nexus.tools.system import get_system_status


async def main() -> None:
    registry = ToolRegistry()

    registry.register(
        Tool(
            name="open_application",
            description="Launch an allowlisted desktop application. Zen is the default browser unless Firefox is explicitly requested.",
            handler=open_application,
            permission="safe",
        )
    )

    registry.register(
        Tool(
            name="get_running_applications",
            description="List allowlisted desktop applications running for the current user.",
            handler=get_running_applications,
            permission="safe",
        )
    )

    registry.register(
        Tool(
            name="close_application",
            description="Close an allowlisted application. Requires explicit user confirmation.",
            handler=close_application,
            permission="confirm",
        )
    )

    registry.register(
        Tool(
            name="system_status",
            description="Read basic system information.",
            handler=get_system_status,
            permission="safe",
        )
    )

    assistant = NexusAssistant()
    executor = ToolExecutor(registry)
    agent = ToolAgent(assistant, registry, executor)

    print("NEXUS tool agent ready.")
    print("Try: 'Open Zen Browser'")
    print("Try: 'What applications are running?'")
    print("Try: 'Check my system status'")
    print("Type 'quit' to exit.\n")

    while True:
        try:
            user_text = input("You: ").strip()

            if user_text.lower() in {"quit", "exit"}:
                break

            if not user_text:
                continue

            response = await agent.handle(user_text)
            print(f"\nNEXUS: {response}\n")

        except (KeyboardInterrupt, EOFError):
            print()
            break

        except Exception as exc:
            print(f"\nError: {type(exc).__name__}: {exc}\n")


if __name__ == "__main__":
    asyncio.run(main())
