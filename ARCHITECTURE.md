# Architecture

```
            ┌──────────── Qt GUI thread ────────────┐
            │  QML widget/panel  ⇄  ui/bridge.py     │   (queued signals only)
            └──────────────────▲─────────────────────┘
                               │ events / run_coroutine_threadsafe
┌──────────────────────────── asyncio backend thread ─────────────────────────────┐
│                                   EventBus                                       │
│   ▲            ▲              ▲               ▲               ▲          ▲      │
│ VoiceEngine  Orchestrator  ToolExecutor   Notifications   Automation  Control   │
│  capture→VAD   agent loop   validate→      quiet hours,    triggers →  socket   │
│  →wake→STT     memory ctx   assess→policy  desktop/spoken  routines   (unix,    │
│  TTS stream    tasks        →approve→run                               uid chk) │
│     │              │            │                                                │
│  whisper-server  Provider    58 tools ── desktop/hyprland.py (IPC sockets)       │
│  Piper (onnx)   (Ollama)              ── core/process.py (no shell, timeouts)    │
│                    │                  ── vision/perception.py (grim, OCR, VLM)   │
│              MemoryManager ── memory/store.py (SQLite WAL, FTS5, vectors)         │
└──────────────────────────────────────────────────────────────────────────────────┘
```

## Principles

- **One owner per concern.** Only `desktop/hyprland.py` talks to the
  compositor. Only `core/process.py` starts processes. Only `memory/store.py`
  touches SQLite. Only `security/policy.py` decides permissions.
- **Events, not callbacks.** Components publish typed `Event`s (with a trace ID
  that follows a request through every log line) and never call the UI. The UI
  bridge subscribes to `*` and re-emits on the Qt thread.
- **The model never holds authority.** Tool calls from the model are
  proposals. `ToolExecutor` validates arguments (pydantic), lets the tool assess
  the concrete call (a tool may raise its risk but never lower it), asks the
  policy engine, requests approval if needed, then runs with a timeout and an
  output cap.

## Request lifecycle

1. Text from the UI, terminal or control socket, or a transcript from the
   voice engine, goes to `Orchestrator.submit()`. A new request pre-empts a
   running one; completed steps are kept.
2. A task is created (`planning`) and phrase-triggered routines are checked.
3. Memory retrieval (hybrid FTS5 + embeddings) produces a context note.
   `ToolSelector` picks the core tools plus keyword-matched categories (about 30
   of 58), which keeps the prompt small for a 1.7B model on CPU.
4. Agent loop (up to `tools.max_steps`): stream the reply, which is published
   as `response_chunk` events for the UI and TTS. Native tool calls, or calls
   written as text and recovered, run through the executor. Results are fed
   back as tool messages.
5. Honesty guards:
   - A reply that claims an action no tool performed is withdrawn and retried
     once, then annotated.
   - A request that needs live data but was answered without a tool is retried
     once with a nudge.
6. The turn is persisted. Durable facts are extracted to memory in the
   background by the fast model.

## Voice pipeline

`AudioCapture` (PortAudio callback; 80 ms int16 frames; bounded queue that
drops the oldest frame) feeds `Segmenter` (Silero VAD, about 0.3 ms per frame).
A finished utterance is handled according to the mode:

- **sleep:** transcribe at most 3 s. If it starts with the wake word, use the
  rest as the command ("NEXUS, open Firefox") or start listening.
- **listen / followup:** transcribe fully and submit.
- **busy (thinking or speaking):** only "stop" or "NEXUS …" acts, and it
  interrupts. Our own speech is ignored by comparing it with recently spoken
  text.

TTS: response chunks go to `SentenceBuffer`, then Piper (in a thread), then
`AudioPlayer`. The player interrupts within 40 ms and publishes its real output
level for the visualiser. Approvals can be answered by voice ("yes"/"no").

## Persistence (XDG)

| Path | Contents |
|---|---|
| `~/.config/nexus/config.toml` | User settings (written by the Settings UI; validated) |
| `~/.local/share/nexus/nexus.db` | Conversations, memories (+FTS, vectors), tasks, routines, notifications (mode 600) |
| `~/.local/state/nexus/audit.jsonl` | Security audit log (mode 600, secrets redacted) |
| `~/.local/state/nexus/logs/nexus.jsonl` | Rotating JSON logs |
| `$XDG_RUNTIME_DIR/nexus/` | Instance lock, control socket |
| `~/.cache/nexus/` | Temporary screenshots (deleted after use), edit backups |

## Rendering

Qt Quick uses OpenGL on Wayland by default. `ui.graphics_api = "vulkan"`
selects Vulkan (verified working on this machine). The backend in use is
measured at runtime and shown in Diagnostics. Wayland clients cannot position
themselves, so `ui/app.py` floats, moves and pins the window through Hyprland
IPC. Hyprland 0.55+ replaced text dispatchers with a Lua API
(`hl.dsp.window.float{…}`); the adapter detects which dialect is running.
Because Hyprland replies "ok" even for unknown windows, actions are verified by
re-querying.
