# Roadmap

Legend: ✅ done and verified on this machine · 🔶 partial · ⬜ not started

| Phase | Commit | Status |
|---|---|---|
| 0 Environment audit | `b242ae7` | ✅ |
| 1 Architectural foundation | `44cfc99` | ✅ |
| 2 Text conversation, tools, security, memory store | `3e5eca4` | ✅ |
| 3 Voice | `0bd5b8f` | ✅ |
| 4 Qt/QML interface | `c882153` | ✅ |
| 5–9 Memory, computer control, vision, tasks, automation | in 2–4 | ✅ (see below) |
| 10 Polish, benchmark, docs | latest | ✅ |

## How each phase was verified

- **1:** Config layering and validation, log redaction (including bearer
  tokens), event bus, lock, health checks. Unit tests.
- **2:** Live runs with `qwen3:1.7b`:
  - `open_application` opened Thunar.
  - `list_windows` returned the real windows.
  - `remember` stored a memory.
  - A disk-space question first got a made-up answer; this is now caught and
    retried with `inspect_disk_usage`.
  - The approval path was declined and audited.
  - Policy matrix, path guard, command classifier (shell operators,
    `find -delete`, `pacman -S`…), SSRF guard. Unit tests.
- **3:** Wake word and command, end to end, through real Piper → Silero VAD →
  whisper-server ("Nexus, open the file manager" was segmented and matched).
  The live engine with injected audio woke, ran `get_datetime` and spoke the
  answer. Barge-in, the follow-up window and spoken approvals are implemented;
  they have not yet been exercised with a real microphone by a person.
- **4:**
  - The UI was launched on Hyprland 0.56 and screenshotted: compact, expanded,
    approval card, settings, diagnostics and memory.
  - The window placed itself middle-left, floating and pinned, through the Lua
    dispatch API.
  - Control socket commands worked, and an approval was denied through
    `--cancel` (the window stayed open).
  - Every QML page loads offscreen without warnings (tests/ui).
- **5:** Hybrid FTS5 + nomic-embed-text search (13 ms median), secret refusal,
  dedupe, extraction, export, UI editing.
- **6:** Desktop tools live on Hyprland's Lua API, with focus verified by
  re-query. 74 desktop entries indexed.
- **7:** grim capture 0.2 s, RapidOCR 2.4 s (69 lines read correctly).
  gemma3:4b description 16 s on CPU, which misidentified the app; OCR text is
  passed alongside to ground it.
- **8:** Task state machine with persisted steps; interrupted tasks are marked
  on startup and resumable from the Tasks page.
- **9:** Routine engine with seven trigger types and a safety validator (no
  level-3 tools, no self-modifying routines); quiet hours and mute.
- **10:** `nexus --benchmark` (results in ENVIRONMENT_REPORT.md), systemd user
  service (opt-in, asks), troubleshooting guide.

## Next steps (not done)

1. **GPU inference.** Install `ollama-cuda` (needs sudo). This is the largest
   single improvement; most of the 10 s per tool turn is prompt processing on
   the CPU.
2. **Train a "nexus" openWakeWord model** to replace transcription-based wake
   detection. This lowers latency, and false wakes would no longer depend on
   whisper.
3. **Wider tool-use evaluation.** Build a fixed prompt set with expected tools
   and re-run it whenever the model or prompt changes. The scratch benchmark
   used 8 prompts.
4. **`wtype`** for `type_text`. Optionally ydotool for apps that ignore
   Wayland virtual keyboards.
5. **MCP client** (optional in the spec). The tool registry already loads
   plugins from entry points and configured directories. MCP servers would be
   added as explicitly configured, trusted tool providers.
