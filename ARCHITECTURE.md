# Architecture

## Shape

NEXUS runs as one process. An asyncio event loop owns all backend work.
Blocking work (audio devices, whisper.cpp, Piper) runs in worker threads and
reports back through the event bus. The Qt UI (Phase 4) gets its own thread and
talks to the backend only through a bridge object. It never calls AI code
directly.

```
 frontends: text CLI │ Qt/QML UI (P4) │ Quickshell overlay (socket)
                └──────────┬──────────┘
                     AppContext  (nexus/app/bootstrap.py)
        ┌────────────┬─────┴──────┬──────────────┐
     config        EventBus    StateManager   ServiceManager
   (layered TOML)  (pub/sub)   (state+health)  (start/stop)
                       │
   orchestrator (P2) ──┼── ai provider ── Ollama
                       ├── tools ── security policy ── desktop/fs/terminal
                       ├── memory (SQLite)
                       └── voice: capture → VAD → wake → STT │ TTS
```

## Implemented components (Phase 1)

| Module | Responsibility |
|---|---|
| `core/events.py` | `Event` dataclass (type, payload, source, trace_id, event_id, UTC timestamp), the `EventType` catalogue, and a `current_trace` context variable so every event raised while handling one request shares a trace ID |
| `core/event_bus.py` | Async pub/sub with exact, `prefix.*` and `*` patterns; sync or async handlers; per-handler timeout and error isolation; bounded history; `publish_threadsafe` for worker threads |
| `core/config.py` | Dataclass-defined defaults → `~/.config/nexus/config.toml` → `NEXUS__SECTION__KEY` env vars. Type-checked, range-validated, versioned with migration, and atomic writes via `save_user_settings` |
| `core/paths.py` | XDG config/data/cache/state directories |
| `core/logger.py` | Console plus rotating JSON-lines file (`~/.local/state/nexus/logs/nexus.jsonl`) with trace IDs and redaction of tokens, keys and passwords |
| `core/state.py` | `AssistantState` (idle, listening, processing, thinking, executing, speaking, awaiting_approval, error) and component health; publishes only real transitions |
| `core/lifecycle.py` | `ServiceManager` (ordered start, reverse stop, optional-service failure isolation) and `SingleInstanceLock` (flock) |
| `diagnostics/health.py` | Concurrent, time-bounded dependency checks |
| `app/cli.py`, `app/text_mode.py` | `nexus` entry point and terminal frontend |

## Legacy components (pre-restructure; to be migrated)

`brain/` (Ollama client, persona, regex ToolAgent), `tools/` (Hyprland app
control), `memory/database.py` (conversation store), and `voice/` (wake word,
STT, Chatterbox TTS, UI socket bridge). Phase 2 replaces `brain/tool_agent.py`
with the orchestrator, a provider abstraction, a schema-validated tool
framework and the policy engine.

## Decisions

1. **Python 3.14 + existing `.venv`.** Every dependency verified so far runs on 3.14.
2. **TOML, stdlib-parsed.** No YAML dependency; `tomli-w` only for writing settings.
3. **Dataclasses are the single source of config defaults.** `config/config.example.toml` is generated from them (`nexus --dump-config`), so docs cannot drift.
4. **Health is observed, not assumed.** Components report what they measured. Missing pieces degrade features instead of crashing.
5. **Security lives outside the model.** The policy engine (Phase 2) decides; model output is only a request.
