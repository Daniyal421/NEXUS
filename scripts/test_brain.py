
import asyncio

from nexus.brain.llm import OllamaClient, OllamaError


async def main() -> None:
    client = OllamaClient(model="qwen3:1.7b")

    messages = [
        {
            "role": "system",
            "content": (
                "You are NEXUS, a concise, intelligent desktop "
                "assistant. Be direct, dry-witted when appropriate, "
                "and never claim to have performed an action you "
                "have not performed."
            ),
        },
        {
            "role": "user",
            "content": "Introduce yourself in two short sentences.",
        },
    ]

    print("NEXUS: ", end="", flush=True)

    try:
        async for chunk in client.stream(messages):
            print(chunk, end="", flush=True)
        print()
    except OllamaError as exc:
        print(f"\nNEXUS error: {exc}")


if __name__ == "__main__":
    asyncio.run(main())
