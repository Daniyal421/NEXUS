
import asyncio
import logging
import signal

from nexus.brain.assistant import NexusAssistant
from nexus.brain.llm import OllamaError
from nexus.brain.router import ModelTier
from nexus.brain.runtime import PersistentToolAgent
from nexus.brain.tool_agent import ToolAgent
from nexus.core.config import load_config
from nexus.core.event_bus import EventBus
from nexus.core.events import Event
from nexus.core.logger import setup_logging
from nexus.core.state import NexusMode, NexusState
from nexus.tools.bootstrap import create_tool_executor


async def run() -> None:
    config = load_config()
    setup_logging(config.log_dir)

    logger = logging.getLogger("nexus")
    bus = EventBus()
    state = NexusState(running=True)
    stop_event = asyncio.Event()

    loop = asyncio.get_running_loop()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except (NotImplementedError, RuntimeError):
            pass

    async def log_event(event: Event) -> None:
        logger.info("Event received: %s | %s", event.name, event.payload)

    bus.subscribe("*", log_event)

    assistant = NexusAssistant(
        tier=ModelTier.NORMAL,
        memory_path=config.data_dir / "nexus_memory.db",
    )
    executor = create_tool_executor()
    agent = ToolAgent(
        assistant=assistant,
        registry=executor.registry,
        executor=executor,
    )
    runtime = PersistentToolAgent(agent)

    logger.info("NEXUS initializing.")

    await bus.publish(
        Event(
            "nexus.started",
            {
                "mode": state.mode.value,
                "project_dir": str(config.project_dir),
                "conversation_id": assistant.conversation_id,
            },
        )
    )

    print("\nNEXUS online.")
    print("Commands: /help, /new, /history, /exit")
    print("Type a message to interact with NEXUS.\n")

    try:
        while not stop_event.is_set():
            try:
                user_text = await asyncio.to_thread(
                    input,
                    "You > ",
                )
            except (EOFError, KeyboardInterrupt):
                break

            user_text = user_text.strip()
            if not user_text:
                continue

            command = user_text.casefold()

            if command in {"/exit", "/quit"}:
                break

            if command == "/help":
                print(
                    "\n/help     Show commands\n"
                    "/new      Start a fresh conversation\n"
                    "/history  Show saved conversations\n"
                    "/exit     Shut down NEXUS\n"
                )
                continue

            if command == "/new":
                assistant.reset_conversation()
                agent.pending_confirmation = None
                agent.pending_window_selection = None
                print("NEXUS > New conversation started.\n")
                continue

            if command == "/history":
                conversations = assistant.memory.list_conversations()
                if not conversations:
                    print("NEXUS > No saved conversations.\n")
                    continue

                print("\nSaved conversations:")
                for conversation in conversations:
                    print(
                        f"  #{conversation['id']} "
                        f"{conversation['title']} — "
                        f"{conversation['message_count']} messages"
                    )
                print()
                continue

            try:
                reply = await runtime.handle(user_text)
                print(f"\nNEXUS > {reply}\n")
            except OllamaError as exc:
                logger.warning("Ollama request failed: %s", exc)
                print(
                    "\nNEXUS > I can't reach the local language model. "
                    "Check that Ollama is running and the selected model "
                    "is available.\n"
                )
            except Exception:
                logger.exception("Conversation turn failed.")
                print(
                    "\nNEXUS > That request failed. "
                    "The error has been recorded in the log.\n"
                )

    finally:
        state.mode = NexusMode.STOPPING
        state.running = False
        await bus.publish(Event("nexus.stopping"))
        logger.info("NEXUS shut down cleanly.")
        print("\nNEXUS offline.")


def main() -> None:
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
