import asyncio

from nexus.brain.assistant import NexusAssistant


async def main() -> None:
    nexus = NexusAssistant()

    try:
        first = await nexus.respond(
            "Remember this for our conversation: my project is called NEXUS."
        )
        print(f"\nNEXUS: {first}")

        second = await nexus.respond(
            "What is my project called? Answer briefly."
        )
        print(f"\nNEXUS: {second}")

    except Exception as exc:
        print(f"\nTest failed: {exc}")


if __name__ == "__main__":
    asyncio.run(main())
