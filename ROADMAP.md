# Roadmap

Legend: ✅ done and verified · 🔶 partial · ⬜ not started

## Phase 0 — Environment audit ✅
`ENVIRONMENT_REPORT.md`. The existing code is committed as the git baseline `b242ae7`.

## Phase 1 — Architectural foundation ✅ (2026-12-17)
- ✅ Package metadata (`pyproject.toml`), `nexus` console script, `python -m nexus`
- ✅ Layered, validated, versioned config with XDG paths; settings writer
- ✅ Structured JSON logging with secret redaction and trace IDs
- ✅ Typed events and an async event bus (patterns, thread-safe publish, bounded history)
- ✅ State manager (assistant state + component health)
- ✅ Service lifecycle manager and single-instance lock
- ✅ Health checks and `nexus --diagnose/--status`
- ✅ One-time copy of the legacy database to `~/.local/share/nexus/nexus.db`
- ✅ Removed 18 empty placeholder modules and 7 `.bak` files (recoverable from git)
- Tests: 49 pass. 5 legacy tests are marked strict-xfail with reasons (see SECURITY.md)

## Phase 2 — Text conversation on the new core ⬜ (next)
Provider protocol + Ollama provider (streaming, parameters from config, model
manager with hot switching); orchestrator owning the request lifecycle; tool
framework with pydantic schemas, timeouts and output caps; policy engine with
risk levels 0–3, an approval flow and an audit log; port Hyprland tools to a
`desktop/hyprland.py` adapter; retire `brain/tool_agent.py`.
**Milestone:** ENVIRONMENT_REPORT §G.

## Phase 3 — Voice ⬜
Piper voice download + TTS service, ring-buffered capture, VAD, wake word
service (interim model; "nexus" custom model investigated), whisper.cpp
service, barge-in/interruption, follow-up window without the wake word.

## Phase 4 — Qt/QML interface ⬜
PySide6 in the venv, floating widget, real-signal visualiser, conversation,
tasks, approvals, settings pages bound to `save_user_settings`.

## Phase 5 — Memory ⬜ · Phase 6 — Computer control ⬜ · Phase 7 — Vision ⬜
## Phase 8 — Autonomous tasks ⬜ · Phase 9 — Proactive/automation ⬜ · Phase 10 — Polish ⬜
