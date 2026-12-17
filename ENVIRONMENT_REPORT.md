# NEXUS — Environment Report

Audit date: 2026-12-17. Everything below was measured on this machine, not assumed.

## A. Environment

| Area | Finding |
|---|---|
| OS / kernel | Arch Linux, `7.2.10-zen1-1-zen`, 16 logical CPUs, 14 GiB RAM, 264 GB free |
| Session | Wayland (`wayland-1`), Hyprland 0.56.2, `HYPRLAND_INSTANCE_SIGNATURE` set |
| Python | System `/usr/bin/python3` = **3.14.8**. `uv` 0.12 available. uv-managed CPython 3.11 also present |
| GPU | NVIDIA RTX 3050 Laptop, **4096 MiB VRAM**, driver 615.78.08, ~15 MiB used at idle |
| CUDA | `nvcc` 13.4 at `/opt/cuda` |
| Vulkan | `vulkan-icd-loader` + `nvidia-utils` installed; `vulkaninfo` (vulkan-tools) **not installed**, so Vulkan was not probed directly |
| Qt | qt6-base / qt6-declarative / qt6-multimedia **6.12.0**; system **PySide6 6.12.0** imports under Python 3.14 (incl. QtQuick) |
| Quickshell | `qs` installed; `~/.config/quickshell/nexus/shell.qml` is an existing NEXUS overlay |
| Ollama | 0.40.5, service active. Models: `qwen3:1.7b` (tools, thinking), `qwen3:0.6b`, `llama3.2:3b` (tools), `YuriBot`, `remnantinstruct-8b` (5 GB each). **Gemma 3 4B is not installed** |
| whisper.cpp | `~/whisper.cpp` built, `whisper-cli`/`whisper-server` present, model `ggml-base.en.bin`. **CPU-only build** (no CUDA/Vulkan ggml backend). jfk.wav (11 s) transcribed in **0.59 s** wall, 8 threads |
| Piper | `piper-tts` 1.8.0 installed in `~/NEXUS/.venv` (Py 3.14). **No voice models (`*.onnx`) found anywhere** |
| openWakeWord | 0.4.0 in `.venv`. Bundled models only (`hey_jarvis`, `alexa`, `hey_mycroft`, …). **No "nexus" model exists** |
| onnxruntime | 1.31 in `.venv`; `onnxruntime` and `onnxruntime-gpu` both installed (conflict) → providers are CPU only |
| Audio | PipeWire 1.6.9 (Pulse compat). One input `alsa_input.pci-0000_05_00.6.analog-stereo`, one output (analog stereo) |
| Desktop tools | `grim`, `slurp`, `notify-send`, `wl-copy`, `hyprctl` present. **Missing:** `wtype`, `ydotool`, `tesseract`, `vulkan-tools` |

## B. Assessment of existing code (`~/NEXUS`, ~3,900 lines, committed as baseline `b242ae7`)

Works / worth keeping:
- `brain/llm.py` — async Ollama client with streaming and native tool calls. Solid.
- `memory/database.py` — SQLite conversations/messages with WAL, sensible schema.
- `tools/applications.py` — Hyprland window listing/focus/launch/close via `hyprctl -j`, allowlisted apps.
- `brain/personality.py` — a detailed persona prompt that already matches the spec's tone.
- `voice/stt.py`, `voice/wakeword.py`, `voice/microphone.py` — functional whisper.cpp + openWakeWord pipeline.
- `voice/ui_bridge.py` + Quickshell overlay — Unix-socket UI state protocol.

Problems:
- Config: `config/config.toml` and `pyproject.toml` are **empty**; data/logs live inside the source tree (not XDG).
- 21 empty placeholder modules (`ui/*`, `vision/*`, `voice/vad.py`, `voice/kokoro.py`, `tools/shell.py`, …).
- Five `*.bak` copies of `tool_agent.py`/`applications.py`/`bootstrap.py` in the source tree.
- `brain/tool_agent.py` (829 lines) is mostly regex intent routing for four apps; hard to extend.
- Permission model is 3 strings (`safe/confirm/blocked`); no audit log, no argument validation.
- Event bus has no timestamps, trace IDs, or bounded queue; not used by voice path at all.
- Voice loop is synchronous and blocking; TTS is **Chatterbox** (PyTorch, 6 GB venv on Py 3.11) — heavy for 4 GB VRAM and not the spec's Piper.
- Tests: **24 pass, 5 fail** — the failing tests expect a yes/no close-confirmation flow the code deliberately removed. Tests and code disagree.
- Wake word is "Hey Jarvis", not "NEXUS".

## C. Target architecture

Kept as one Python package, `nexus/`, in this repo. One asyncio process with a Qt UI thread.

```
nexus/
  core/        events (typed, trace IDs), event_bus (async, bounded), config (layered TOML, XDG),
               logging (structured), state (assistant state machine), lifecycle (service registry)
  ai/          provider protocol, ollama provider, model manager, prompts, structured tool calls
  conversation/orchestrator: request lifecycle, planner, task manager
  tools/       registry, pydantic schemas, executor (timeouts, output caps), built-in tools
  security/    risk levels 0–3, policy engine, path guard, audit log
  memory/      SQLite store, FTS5, (optional) sqlite-vec, retrieval, memory manager
  voice/       capture (ring buffer), VAD, wake word, whisper.cpp STT, Piper TTS, interruption
  desktop/     Hyprland adapter (single place for hyprctl/IPC socket), apps, windows
  vision/      grim capture, OCR, vision-model provider
  automation/  triggers, scheduler, workflows      notifications/  manager + freedesktop
  ui/          PySide6 bridge + QML (assistant widget, visualiser, settings)
  diagnostics/ health checks, system report         app/  CLI entry point (`nexus`)
```

Key decisions:
1. **Python 3.14** with the existing `.venv`. Every dependency checked so far (openwakeword, onnxruntime, piper-tts, httpx, numpy, PySide6 6.12) already runs on 3.14, so no downgrade is needed. Chatterbox's Py 3.11 venv stays untouched but is no longer the default.
2. **TOML config** (stdlib `tomllib`, which the code already uses) layered as repo defaults, then `~/.config/nexus/config.toml`, then env vars.
3. **Pydantic** for tool argument schemas: it validates untrusted model output and generates the JSON schema Ollama needs.
4. **Default LLM `qwen3:1.7b`** (installed, tool-capable, fits easily in VRAM). Gemma 3 4B becomes an option once pulled; it is not tool-trained in Ollama, so it suits chat-only use.
5. UI: **PySide6 + QML** window for the main interface. The Quickshell overlay keeps working through the socket bridge as an alternative frontend.

## D. Phased plan

0 Audit (this document) → 1 Foundation → 2 Text conversation via provider abstraction + new tool framework/security → 3 Voice (Piper, VAD, wake word, interruption) → 4 Qt/QML UI → 5 Memory (long-term, FTS, management) → 6 Computer control expansion → 7 Vision → 8 Multi-step tasks → 9 Automation/notifications → 10 Polish. Progress lives in `ROADMAP.md`.

## E. Dependencies that genuinely need installing

Python (into project `.venv`, no system change): `pytest`, `pydantic`, `tomli-w` (writing settings), later `sqlite-vec` (optional).
Models (user download, no root): a Piper voice (e.g. `en_GB-alan-medium`, ~60 MB); optionally `gemma3:4b` via `ollama pull`.
System packages (**will ask before installing**): `wtype` (text input on Wayland), `tesseract` + `tesseract-data-eng` (OCR), `vulkan-tools` (diagnostics only). Optionally rebuild whisper.cpp with `-DGGML_CUDA=1` — CPU is already fast enough for base.en.
Fix: remove the duplicate `onnxruntime` CPU wheel (only if GPU wake word is wanted; CPU is fine for wake word).

## F. Risks and hardware limits

- **4 GB VRAM**: one ~2 GB LLM + whisper base (CPU) + Piper (CPU) is safe. Never co-load a vision model and a 3B+ LLM; vision runs sequentially with an explicit unload.
- **"NEXUS" wake word**: no pretrained model exists. Training a custom openWakeWord model needs synthetic data generation (hours, separate step). Interim plan: configurable bundled model (`hey_jarvis`) plus a whisper-verified "nexus" keyword spotter behind VAD. Accuracy and CPU cost must be measured.
- **Small models and tool calling**: 1–3B models misformat tool calls. Mitigation: strict schema validation, one repair retry, deterministic fast paths for common commands.
- **Wayland input automation**: `wtype` covers keyboard only; mouse needs `ydotool` with a root daemon. Deferred and gated by permission level 3.
- **Echo/self-trigger** during TTS: barge-in needs mic gating or echo cancellation (PipeWire `echo-cancel` module) — must be tested on real hardware.

## G. First working milestone (end of Phase 2)

`nexus --text` starts in under 2 s and passes health checks. It reports Ollama/whisper/Piper/mic/Hyprland status honestly. It holds a streamed conversation with `qwen3:1.7b` using the NEXUS persona. "Open firefox" and "list my windows" run through validated tool calls. A close-window request triggers an approval prompt enforced by the policy engine, not the model. Every action lands in an audit log under `~/.local/state/nexus/`, conversation history survives a restart, and `pytest` is green.

## H. Measured performance after the build (2026-12-17, `nexus --benchmark`)

| Measurement | Result |
|---|---|
| Backend startup (no voice) | 2.0 s |
| LLM `qwen3:1.7b` first token (short prompt, warm) | 33 ms |
| Full turn with one tool call (about 30 tool schemas in the prompt) | 10.7 s, mostly prompt processing on the **CPU** |
| Where models run | **CPU**: the Arch `ollama` package has no CUDA. `ollama-cuda` would use the RTX 3050 |
| Memory search (FTS5 + embeddings) | 13 ms median |
| whisper.cpp `base.en`, 11 s clip (warm server) | 0.79 s |
| Piper voice load / first sentence | 0.98 s / 78 ms for 2.8 s of audio |
| VAD per 80 ms frame (cost while idle and listening) | 0.32 ms (0.4 % of one core) |
| Screen capture / OCR (69 lines) / gemma3:4b description | 0.2 s / 2.4 s / 16 s |
| Qt Quick renderer | OpenGL on Wayland (Vulkan also verified to work) |
| UI process RSS | about 470 MB (Qt + ONNX runtimes + whisper client) |

Environment discovered during the build: Hyprland 0.56 replaced text dispatchers
with a Lua API (`hl.dsp.*`) and replies "ok" even for unknown windows. NEXUS
detects the dialect and verifies results.
