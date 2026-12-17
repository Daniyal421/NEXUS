
import asyncio
import json

from nexus.brain.llm import OllamaClient


async def main() -> None:
    client = OllamaClient(model="qwen3:1.7b")

    tools = [
        {
            "type": "function",
            "function": {
                "name": "open_application",
                "description": (
                    "Launch an installed application from the approved "
                    "list. Use name='zen' for Zen Browser."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "name": {
                            "type": "string",
                            "enum": ["zen", "firefox", "terminal", "files"],
                        }
                    },
                    "required": ["name"],
                },
            },
        }
    ]

    messages = [
        {
            "role": "system",
            "content": (
                "You are NEXUS. Use the open_application tool when the "
                "user asks to open an application. Do not claim to have "
                "opened anything yourself."
            ),
        },
        {"role": "user", "content": "Open Zen Browser now. Call the open_application tool with name set to zen."},
    ]

    try:
        result = await client.chat_completion(
            messages,
            tools=tools,
        )
        print(json.dumps(result, indent=2))
    except Exception as exc:
        print(f"Test failed: {exc}")


if __name__ == "__main__":
    asyncio.run(main())
