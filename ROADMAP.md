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

## Computer control (added 2026-12-17)

Verified on this machine:
- Browser tools against a real headless Zen with a throwaway profile (7 tests):
  - tabs, open, read, type, click and close all work;
  - a "Send" button raises a level-3 approval, and denying it blocks the click;
  - password fields are refused;
  - Enter in a non-search field asks first.
- Live with `qwen3:4b-instruct` on the CPU:
  - "open example.com and tell me what the page heading says" → `open_url` and
    `browser_read_page`, correct answer, 88 s;
  - "draft an email … then open youtube.com" → both tools called, YouTube opened.
- `click_on_screen` on a real test window: OCR found the label and `wlrctl`
  clicked it, after a level-2 approval.
- `type_text` into a real Qt window, including non-ASCII text.

Not yet verified:
- Driving the user's real Zen, which needs one restart after `--setup-browser`.
- Gmail drafting and sending while signed in.
- YouTube autoplay.
- Speed on the GPU.

Next:
1. After the GPU works, re-run a wider live evaluation of multi-step requests.
2. Tool schemas take about 3–4k tokens per request. Trim them if responses are
   slow on the GPU too.
3. Optional: a small browser extension, so Zen needs no remote-control port and
   a crash can't leave the session locked.

## Shell front end (added 2026-12-17)

NEXUS no longer opens an app window. `nexus` runs in the background
(`nexus/app/daemon.py`) and starts a Quickshell front end (`nexus/ui/shell/`)
styled to sit next to tide-island: a capsule in the top strip, a drop-down card
and a right-hand sidebar. They talk over `$XDG_RUNTIME_DIR/nexus/shell.sock`
(`nexus/ui/shell_server.py`; 0600, same-user, JSON lines). The old Qt window is
still available as `nexus --window` / `ui.frontend = "window"`.

Verified on this machine (Hyprland 0.56, Quickshell 0.3.2, tide-island 1.0.39):
- daemon starts, launches the shell, and stops it again on exit
- idle orb, listening waveform (push-to-talk), Stop returning to the wake-word wait
- typed request: card shows the request, plain-language steps with ✓, streamed reply
- approval card (level 2 web search): Deny / Allow; Allow resolved the real request
- sidebar opens via `nexus --toggle` and Quickshell IPC; Commands tab loads the catalog
- `tests/unit/test_shell_frontend.py`: protocol, approvals over the socket,
  labels, catalog accuracy against the tool registry and risk policy

Not verified: multi-monitor setups (the shell uses the first screen), the
`top-left` position, and how the capsule looks with tide-island auto-hide on.

## Not hearing itself (added 2026-12-17)

Reported: NEXUS picked up its own voice as input. Reproduced on this laptop
(speakers next to the internal mic, own voice at the mic ≈ −12…−20 dB): with the
protection off, the end of a 14 s reply became a new request ("find the way.").
Fix (`nexus/voice/echo.py`): PipeWire WebRTC echo canceller in monitor mode
(child process, removed on exit), a playback-aware gate that learns how loud its
own echo is, and a transcript check that only applies to speech overlapping
its playback. Live harness (real mic/speakers, scripted brain, reply ending in
"Nexus"): 0 phantom requests in 5 runs with protection, 1 in 1 without; the gate
alone blocked ~96% of echo frames. Not verified: talking over it with a real
human voice (barge-in threshold), and Bluetooth headsets.
