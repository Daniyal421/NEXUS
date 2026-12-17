"""Interactive terminal frontend on the orchestrator (streaming + approvals)."""

from __future__ import annotations

import asyncio
import signal
import sys

from nexus.app.bootstrap import AppContext
from nexus.app.runtime import NexusRuntime
from nexus.core.events import Event, EventType

HELP = """\
/help              this help
/status            component health
/model [name]      show or switch the chat model
/models            list installed models
/new               start a new conversation
/history           saved conversations
/memory [query]    list or search memories
/forget <id>       delete a memory
/tasks             recent tasks
/routines          automation routines
/notifications     notification history
/voice on|off      start/stop the voice engine (wake word: "NEXUS")
/exit              quit
"""

DIM, RESET, CYAN, YELLOW = "\033[2m", "\033[0m", "\033[36m", "\033[33m"


async def _ainput(prompt: str) -> str:
    return await asyncio.to_thread(input, prompt)


async def run_text(ctx: AppContext, *, voice: bool = False) -> int:
    rt = NexusRuntime(ctx)
    s = rt.services
    tty = sys.stdout.isatty()
    color = (lambda c, t: f"{c}{t}{RESET}") if tty else (lambda c, t: t)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM,):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            pass

    streaming = {"active": False}

    def on_chunk(e: Event) -> None:
        if e.payload.get("retract"):
            if streaming["active"]:
                print(color(DIM, f"  [{e.payload.get('reason', 'withdrawn')}]"), flush=True)
                streaming["active"] = False
            return
        if not streaming["active"]:
            print(color(CYAN, "\nNEXUS > "), end="", flush=True)
            streaming["active"] = True
        print(e.payload.get("text", ""), end="", flush=True)

    def on_tool(e: Event) -> None:
        if streaming["active"]:
            print()
            streaming["active"] = False
        mark = {"tool.started": "→", "tool.completed": "✓", "tool.failed": "✗"}[e.type]
        detail = e.payload.get("summary", "")
        if e.type != "tool.started":
            detail += f"  ({e.payload.get('result', e.payload.get('error', ''))[:100]})"
        print(color(DIM, f"  {mark} {detail}"), flush=True)

    async def on_approval(e: Event) -> None:
        p = e.payload
        print(color(YELLOW, f"\n  ⚠ Approval needed (risk level {p['level']}: {p['reason']})\n    {p['summary']}"))
        try:
            answer = await _ainput("    Allow? [y/N] ")
        except EOFError:
            answer = "n"
        s.approvals.resolve(p["id"], answer.strip().lower() in ("y", "yes"))

    def on_notification(e: Event) -> None:
        print(color(YELLOW, f"\n  🔔 {e.payload.get('title')}: {e.payload.get('body', '')}"), flush=True)

    s.bus.subscribe(EventType.RESPONSE_CHUNK, on_chunk)
    for t in ("tool.started", "tool.completed", "tool.failed"):
        s.bus.subscribe(t, on_tool)
    s.bus.subscribe(EventType.APPROVAL_REQUIRED, on_approval)
    s.bus.subscribe("notification.shown", on_notification)
    if voice:
        s.bus.subscribe(EventType.SPEECH_RECOGNIZED, lambda e: print(color(DIM, f"\n  🎤 {e.payload.get('text')}"), flush=True))

    await rt.start(with_voice=voice)
    status = await s.models.status()
    print(f"\n{s.config.general.assistant_name} online · model {status.active}" + ("" if status.available else f" (UNAVAILABLE: {status.detail})"))
    if rt.voice:
        print("Voice active — say \"NEXUS\" followed by your request.")
    resumable = await s.tasks.resumable()
    if resumable:
        print(color(DIM, f"{len(resumable)} interrupted task(s); /tasks to see them."))
    print("/help for commands.\n")

    async def command(line: str) -> bool:
        parts = line.split(maxsplit=1)
        cmd, arg = parts[0].lower(), (parts[1] if len(parts) > 1 else "")
        if cmd in ("/exit", "/quit"):
            return False
        if cmd == "/help":
            print(HELP)
        elif cmd == "/status":
            from nexus.app.bootstrap import startup_health

            await startup_health(ctx)
            for name, h in sorted(s.state.health.items()):
                print(f"  {name:<12} {h.status.value:<11} {h.detail}")
        elif cmd == "/models":
            await s.models.refresh()
            for m in s.models._installed:
                print(f"  {'*' if m.name == s.models.active else ' '} {m.name:<40} {m.parameter_size:>6} {m.size_bytes / 1e9:.1f} GB")
        elif cmd == "/model":
            if arg:
                try:
                    info = await s.models.switch(arg)
                    print(f"  Active model: {info.name} ({', '.join(sorted(info.capabilities))})")
                except Exception as exc:
                    print(f"  {exc}")
            else:
                print(f"  {s.models.active}")
        elif cmd == "/new":
            rt.orchestrator.new_conversation()
            print("  New conversation.")
        elif cmd == "/history":
            for c in s.store.list_conversations(15):
                print(f"  #{c['id']:<4} {c['title'][:50]:<50} {c['message_count']} msgs")
        elif cmd == "/memory":
            mems = await (s.memory.search(arg, limit=20) if arg else s.memory.list(limit=30))
            for m in mems:
                print(f"  #{m.id:<4} [{m.kind}] {m.content}")
            if not mems:
                print("  (none)")
        elif cmd == "/forget" and arg.isdigit():
            print("  Deleted." if await s.memory.delete(int(arg)) else "  No such memory.")
        elif cmd == "/tasks":
            for t in await s.tasks.recent(12):
                print(f"  {t.id} {t.state.value:<18} {t.goal[:60]}")
        elif cmd == "/routines" and s.automation:
            for r in await s.automation.list():
                print(f"  #{r['id']} {'on ' if r['enabled'] else 'off'} {r['name']}: {r['summary']}")
        elif cmd == "/notifications" and s.notifications:
            for n in await s.notifications.history(15):
                print(f"  {n['created_at'][:16]} [{n['priority']}] {n['title']}: {n['body'][:60]}")
        elif cmd == "/voice":
            if arg == "off":
                await rt.stop_voice()
                print("  Voice stopped.")
            else:
                print("  Voice started." if await rt.start_voice() else "  Voice failed to start; see /status.")
        else:
            print("  Unknown command. /help")
        print()
        return True

    try:
        while not stop.is_set():
            try:
                line = (await _ainput("You > ")).strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not line:
                continue
            if line.startswith("/"):
                if not await command(line):
                    break
                continue
            streaming["active"] = False
            try:
                result = await rt.orchestrator.submit(line)
            except KeyboardInterrupt:
                await rt.orchestrator.cancel()
                print("\n  [cancelled]")
                continue
            if streaming["active"]:
                print("\n")
            elif result.text:
                print(color(CYAN, "\nNEXUS > ") + result.text + "\n")
    finally:
        await rt.stop()
        print("NEXUS offline.")
    return 0
