"""Interactive terminal frontend.

Phase 1 keeps the pre-existing ToolAgent as the conversation backend, now
running on the shared context (XDG paths, event bus, state, health checks).
Phase 2 replaces the backend with the orchestrator.
"""

from __future__ import annotations

import asyncio
import logging
import signal

from nexus.app.bootstrap import AppContext, startup_health
from nexus.core.events import Event, EventType, current_trace, new_trace_id
from nexus.core.state import AssistantState, HealthStatus

log = logging.getLogger("nexus.text")

HELP = """\
/help     Show commands
/status   Show component health
/new      Start a fresh conversation
/history  Show saved conversations
/exit     Shut down NEXUS
"""


def _print_health(ctx: AppContext) -> None:
    for name, h in sorted(ctx.state.health.items()):
        print(f"  {name:<9} {h.status.value:<11} {h.detail}")


async def run_text(ctx: AppContext) -> int:
    from nexus.brain.assistant import NexusAssistant
    from nexus.brain.llm import OllamaError
    from nexus.brain.runtime import PersistentToolAgent
    from nexus.brain.tool_agent import ToolAgent
    from nexus.tools.bootstrap import create_tool_executor

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            pass

    await startup_health(ctx)
    await ctx.services.start_all()

    assistant = NexusAssistant(memory_path=ctx.config.paths.database)
    executor = create_tool_executor()
    agent = ToolAgent(assistant=assistant, registry=executor.registry, executor=executor)
    runtime = PersistentToolAgent(agent)

    await ctx.bus.publish(Event(EventType.APP_STARTED, {"frontend": "text"}))

    print(f"\n{ctx.config.general.assistant_name} online. /help for commands.")
    if ctx.state.health.get("ollama") and ctx.state.health["ollama"].status != HealthStatus.OK:
        print(f"  ! Language model: {ctx.state.health['ollama'].detail}")
    print()

    try:
        while not stop.is_set():
            read = asyncio.ensure_future(asyncio.to_thread(input, "You > "))
            stopper = asyncio.ensure_future(stop.wait())
            done, _ = await asyncio.wait({read, stopper}, return_when=asyncio.FIRST_COMPLETED)
            stopper.cancel()
            if read not in done:
                break
            try:
                user_text = read.result().strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not user_text:
                continue

            command = user_text.casefold()
            if command in {"/exit", "/quit"}:
                break
            if command == "/help":
                print(HELP)
                continue
            if command == "/status":
                await startup_health(ctx)
                _print_health(ctx)
                print()
                continue
            if command == "/new":
                assistant.reset_conversation()
                agent.pending_confirmation = None
                agent.pending_window_selection = None
                print("NEXUS > New conversation started.\n")
                continue
            if command == "/history":
                for c in assistant.memory.list_conversations():
                    print(f"  #{c['id']} {c['title']} — {c['message_count']} messages")
                print()
                continue

            token = current_trace.set(new_trace_id())
            try:
                await ctx.bus.publish(Event(EventType.USER_REQUEST, {"text": user_text, "modality": "text"}))
                await ctx.state.set_state(AssistantState.THINKING)
                reply = await runtime.handle(user_text)
                await ctx.bus.publish(Event(EventType.RESPONSE_GENERATED, {"text": reply}))
                print(f"\nNEXUS > {reply}\n")
                await ctx.state.set_state(AssistantState.IDLE)
            except OllamaError as exc:
                log.warning("Ollama request failed: %s", exc)
                await ctx.state.set_state(AssistantState.ERROR, "language model unavailable")
                print("\nNEXUS > I can't reach the local language model. Check `nexus --diagnose`.\n")
            except Exception:
                log.exception("Conversation turn failed")
                await ctx.state.set_state(AssistantState.ERROR, "turn failed")
                print("\nNEXUS > That request failed. The error is in the log.\n")
            finally:
                current_trace.reset(token)
    finally:
        await ctx.bus.publish(Event(EventType.APP_STOPPING))
        await ctx.services.stop_all()
        print("\nNEXUS offline.")
    return 0
