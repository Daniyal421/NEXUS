# Feature gap: NEXUS vs Roamies, OpenJarvis, CapriCore, Uvi and Nod

Studied 2026-12-31 from shallow clones in `~/nexus-reference` (outside the NEXUS repos), README and source.

**Licences.** Roamies: AGPL-3.0. CapriCore: GPL-3.0. OpenJarvis: Apache-2.0. Nod: Apache-2.0 (its phonemizer is GPL).
Uvi: MIT. NEXUS has no licence yet, so **no code is copied from any of them**. Every feature below is our own
implementation in NEXUS's Python core and QML UI. No characters, artwork, voices or avatars are taken.

**Platforms.** H = NEXUS on Hyprland (Linux). K = NEXUS-KDE (Plasma). M = NEXUS-MACOS (new).
✓ = supported, ◐ = reduced (reason given), ✗ = not possible (reason given).

## Will be added (missing or partial today)

| # | Feature | Source repo(s) | NEXUS today | How it will be added | Platforms |
|---|---|---|---|---|---|
| 1 | Goal-driven **agent mode**: plan, act, check, recover, continue until done | Nod, OpenJarvis, CapriCore, Roamies | partial: one request can run up to `max_steps` tool calls, with a step list (`update_plan`) | Phase 2: a new agent engine in NEXUS (see below) | H ✓ K ✓ M ✓ |
| 2 | Background agents that report back later | Roamies (`send_agent`), OpenJarvis (`operative`) | missing | Agent goals run as background jobs, with a notification and a spoken summary when done | H ✓ K ✓ M ✓ |
| 3 | Scheduled agent tasks ("every weekday at 8, sum up the tech news") | Roamies, OpenJarvis, Uvi, Nod | partial: routines run fixed actions only | New routine action "agent goal"; last run, pause and run-now shown in the panel | H ✓ K ✓ M ✓ |
| 4 | Learned skills: "remember how to do this", reuse the steps, repair them when an app or site changes | Roamies, Nod, OpenJarvis | missing | A goal that finished well can be saved as a skill (steps + notes). The agent looks skills up and edits them after a fix | H ✓ K ✓ M ✓ |
| 5 | Import skills in the open `SKILL.md` format (agentskills.io) from a file or GitHub link | OpenJarvis, Roamies, Uvi | missing | Instructions-only import with a review screen. Any scripts in a skill are never run automatically | H ✓ K ✓ M ✓ |
| 6 | Prompt-injection defence: text from pages, files and the screen is data, never instructions | Nod (`untrusted.ts`), OpenJarvis (`injection_scanner`) | missing | Tool results are wrapped and labelled as untrusted, a scanner flags instruction-like text, and the policy engine ignores the model's claims of permission | H ✓ K ✓ M ✓ |
| 7 | Approval categories: sending messages, spending money, entering passwords, installing software, system settings | Nod | partial: risk levels and approvals exist, but these categories aren't named | Policy rules in code (not in the prompt) for each category, shown in the approval card | H ✓ K ✓ M ✓ |
| 8 | Action log with live progress, pause and stop | Nod (Usage), OpenJarvis (traces), CapriCore | partial: `audit.jsonl`, Activity page | Agent panel: plan, current step, every action with its result, pause, resume and stop | H ✓ K ✓ M ✓ |
| 9 | Optional **cloud models**, bring your own key (OpenAI-compatible: OpenRouter, Moonshot Kimi K3, LM Studio, llama.cpp, vLLM; and Anthropic) | all five | missing: Ollama only | New providers behind the existing provider interface. Off by default; the UI warns when a request will go to the cloud | H ✓ K ✓ M ✓ |
| 10 | Model routing: heavy jobs go to a stronger (optional) model, small ones stay local | OpenJarvis (routing), Roamies (Lite mode) | partial: tool selection only | `agent_model` / `heavy_model` settings; local by default | H ✓ K ✓ M ✓ |
| 11 | Usage and spending limit for cloud models | Nod, Roamies | missing | Tokens and estimated cost per request, with a monthly limit that blocks further cloud calls | H ✓ K ✓ M ✓ |
| 12 | Deep-thinking toggle | CapriCore | partial: the provider supports `think`, but there's no switch | "Think harder" voice phrase and a panel toggle | H ✓ K ✓ M ✓ |
| 13 | **MCP servers** (stdio), explicitly configured and trusted | Roamies, Uvi, OpenJarvis | missing | MCP client. Servers are listed in the config and need a one-time trust approval; their tools ask before acting unless marked read-only | H ✓ K ✓ M ✓ |
| 14 | User-made tools | CapriCore (user tools) | missing | Covered by #13: you write a small MCP server. No second plugin system | H ✓ K ✓ M ✓ |
| 15 | **Memory section**: upload documents, spreadsheets, images, and notes | CapriCore (Local Brain), OpenJarvis (connectors, chunker), Uvi, Nod | partial: fact memories via voice only, no UI, no files | Phase 3 | H ✓ K ✓ M ✓ |
| 16 | Show which memories were used in a reply | Nod | missing | Phase 3: "Used: …" chips under replies | H ✓ K ✓ M ✓ |
| 17 | Review, edit and forget individual memories in a UI | Roamies, CapriCore, Uvi, Nod | partial: only `forget_memory` by voice | Phase 3 | H ✓ K ✓ M ✓ |
| 18 | Learn facts only from your own words, never from pages or emails it reads | Nod | partial: auto-save reads the whole turn | Auto-save is limited to your messages; tool output never becomes a memory | H ✓ K ✓ M ✓ |
| 19 | "Tell it once": a new fact replaces the old one | Nod | partial: duplicates are possible | On save, a fact that contradicts an older one replaces it (the old one is kept as history) | H ✓ K ✓ M ✓ |
| 20 | Watched folders (e.g. an Obsidian vault) auto-indexed into memory | OpenJarvis (obsidian, notion), CapriCore (Brain folder) | missing | Phase 3: add a folder and it's re-indexed when files change | H ✓ K ✓ M ✓ |
| 21 | Attach a file or image to a single request (drag onto the panel) | CapriCore, Uvi, Roamies | missing | Drop target in the panel: "use once" or "add to Memory" | H ✓ K ✓ M ✓ |
| 22 | Commitments: notices "I'll send Alex the draft tomorrow" and offers a reminder | Roamies | partial: explicit reminders and to-dos only | Detects commitments in your messages and asks once before saving them | H ✓ K ✓ M ✓ |
| 23 | Ask about an **area** of the screen | Roamies | partial: whole screen or focused window | Region select: `slurp` on Hyprland, Spectacle on KDE, `screencapture -i` on macOS | H ✓ K ✓ M ✓ |
| 24 | Point at the next control during a walkthrough | Roamies | missing | OCR + vision finds the control; a highlight overlay marks it. On KDE a plasmoid can't draw over other apps, so it moves the pointer there and names it | H ✓ K ◐ M ✓ |
| 25 | Answer cards beside your work: charts, tables, quizzes | Roamies (`draw`) | missing | Cards rendered in the NEXUS panel (bar and line charts, tables, quiz with retry) | H ✓ K ✓ M ✓ |
| 26 | Screen observation sessions with an interval and expiry | CapriCore | missing | Opt-in session with a visible indicator, auto-expiry and excluded apps. Screenshots are analysed and discarded, never stored | H ✓ K ✓ M ✓ |
| 27 | Initiative limits: per-hour cap, excluded apps | CapriCore | partial: budget, Do Not Disturb, quiet hours exist | Adds an excluded-apps list and a visible "why it's quiet" status | H ✓ K ✓ M ✓ |
| 28 | **WhatsApp bot**: chat with NEXUS from your phone, owner-only (you chose this over Telegram) | CapriCore (Telegram), OpenJarvis (WhatsApp, Telegram), Nod | missing | Meta's official WhatsApp Business Cloud API with its free test number. Incoming messages arrive through a Cloudflare Tunnel that only runs while the bot is on, and the webhook checks Meta's signature. Only your own number is answered. Risky actions still need approval on the PC; voice notes are transcribed | H ✓ K ✓ M ✓ |
| 29 | Voice effects on replies (radio, reverb, a "Jarvis" filter) | CapriCore | missing | Optional DSP on the TTS output, per mode | H ✓ K ✓ M ✓ |
| 30 | "Say that again" replays the last reply without spending credits | CapriCore (reply audio cache) | missing | Caches the last reply's audio | H ✓ K ✓ M ✓ |
| 31 | NEXUS speaks into calls (virtual microphone mixing your mic and its voice) | CapriCore | missing | PipeWire null sink + loopback on Linux. macOS needs a virtual audio driver (BlackHole), which NEXUS won't install by itself | H ✓ K ✓ M ◐ |
| 32 | Timers: stopwatch, pause, snooze | CapriCore | partial: countdown timers only | Stopwatch, pause/resume, snooze a due alert | H ✓ K ✓ M ✓ |
| 33 | News in the briefing (RSS) | OpenJarvis | missing | `[briefing] feeds = [...]`, headlines added to the daily briefing | H ✓ K ✓ M ✓ |
| 34 | Web search engine choice and domain filters | CapriCore | partial: DuckDuckGo only | Wikipedia option, include or exclude domains | H ✓ K ✓ M ✓ |
| 35 | Chess: analyse a position or game with Stockfish (FEN/PGN, or a board on screen) | CapriCore | missing | Analysis and explanation only. **Automatic moves on chess.com are not added** (that's cheating under its fair-play rules). Stockfish is installed only with your OK | H ✓ K ✓ M ✓ |
| 36 | Clipping: save the last N seconds of the screen | CapriCore | missing | `gpu-screen-recorder` replay buffer on Linux (installed only with your OK), ScreenCaptureKit on macOS | H ✓ K ✓ M ✓ |
| 37 | Coding mode: review diffs before writing, approved build and test commands | CapriCore, OpenJarvis | partial: `edit_file`, `write_code`, `code_with_claude` | Agent edits show a diff card first; per-project allowed commands | H ✓ K ✓ M ✓ |
| 38 | Sandboxed Python for calculations and data jobs | OpenJarvis (code interpreter) | missing | `run_python` in a bubblewrap sandbox (no network, temporary folder). macOS uses `sandbox-exec` | H ✓ K ✓ M ✓ |
| 39 | Discord presence ("using NEXUS", no message text) | CapriCore | missing | Optional, off by default, over Discord's local IPC socket | H ✓ K ✓ M ✓ |
| 40 | Update check | Roamies, Uvi | partial: rerunning the installer updates | A daily `git fetch` check shows "an update is available"; it never installs by itself | H ✓ K ✓ M ✓ |
| 41 | macOS version | Roamies, CapriCore, Uvi, Nod, OpenJarvis | missing | Phase 4: NEXUS-MACOS | M ✓ |

## Already in NEXUS (no work needed)

| Feature | Source repo(s) | NEXUS |
|---|---|---|
| Voice chat, wake word, push-to-talk key, follow-up listening | all five | has |
| Captions / subtitles | Uvi | has (island and sidebar captions) |
| Local and cloud TTS (ElevenLabs, Kokoro, Kitten, Supertonic) | all five | has |
| Fact memory, semantic search | all five | has (SQLite + FTS + embeddings) |
| Reminders, timers, to-dos, routines, voice routines | Roamies, CapriCore, Uvi | has |
| Open apps, files, URLs; click and type in apps; window control | Roamies, CapriCore | has |
| Screen questions, OCR | Roamies, CapriCore | has |
| Proactive talk, welcome back, quiet hours, Do Not Disturb | CapriCore (Initiative) | has |
| Calculator, unit conversion, web search, clipboard | CapriCore, Uvi | has |
| YouTube music with a queue | CapriCore (YouTube Music) | has (mpv + yt-dlp) |
| Phone link | CapriCore (mobile) | has (KDE Connect) |
| Hand coding jobs to Claude Code | Roamies (`claudecode`) | has |
| Approval before risky actions, audit log | Nod, OpenJarvis | has (extended in #7, #8) |
| Diagnostics | OpenJarvis (`jarvis doctor`) | has (`nexus/diagnostics`) |
| Separate memory per character | Uvi, CapriCore | has: cute and normal mode keep separate notes (`memory.follow_mode`) |

## Not added, and why

| Feature | Source repo(s) | Reason |
|---|---|---|
| 3D/VRM avatars, roaming characters, tap reactions, dancing to music, cursor pranks | Uvi, Roamies, CapriCore | You asked not to copy their characters or artwork. NEXUS's look is the orb and island, which already react to speech. A 3D avatar would also compete with the model for your 4 GB of VRAM |
| Password vault, entering cards, payments | Nod (Vault, payments) | Conflicts with NEXUS's rule never to store passwords or secrets. The agent stops and hands over to you for passwords and payments (Phase 2) |
| Encrypted "private memory" vault | CapriCore | Same rule. Instead every Memory item has an on/off switch and a "never send to cloud models" flag |
| Recording clicks and replaying them | CapriCore (Task training) | Wayland doesn't let an ordinary app record global input. Learned skills (#4) cover the same need on every platform |
| Voice cloning / training | CapriCore | Training needs far more than 4 GB of VRAM. Cloning other people's voices is also something NEXUS shouldn't make easy |
| Virtual camera showing an avatar in calls | CapriCore | No avatar (see above) |
| Telegram, Signal, iMessage, Slack, Discord and 25 other chat channels | OpenJarvis, Nod | WhatsApp (#28) instead, as you asked. The others can be connected through MCP (#13). Linking your own WhatsApp account unofficially was rejected: it breaks WhatsApp's terms and risks a ban |
| Google OAuth connectors (Gmail, Drive, Calendar), Notion, Linear | OpenJarvis, Uvi, Nod | Each needs a registered OAuth app and sends data to the provider. Available through MCP servers (#13) instead of built in |
| Spotify search-and-play | CapriCore, Uvi | Needs the Spotify Web API with Premium and OAuth. Play, pause and skip already work through `media_control`; search is possible through a Spotify MCP server |
| Health data (Apple Health, Oura, Strava) | OpenJarvis | No such devices or accounts on this setup; Apple Health isn't readable on a Mac |
| Agent-to-agent protocol (A2A) | OpenJarvis | No other agents to talk to; MCP covers interop |
| Benchmarks, evals, DSPy skill optimisation | OpenJarvis, Nod | Research tooling, not a user feature |
| Android app | CapriCore | Out of scope; WhatsApp (#28) and KDE Connect cover the phone |
| Interface translations | Uvi, CapriCore | NEXUS is English only for now |
| Writing drafts in your style from your sent emails | Nod | Needs mail-account API access. Style notes can be added to Memory instead |

## Phase 2 decision: NEXUS's own agent engine, not Nod

Nod is a separate TypeScript app: a Node server, PostgreSQL, and Docker containers for a Linux workspace and a
Chromium browser. On a laptop with 15 GB of RAM that also runs Ollama, that's a second heavy stack. Nod also has its
own memory, approvals, UI and tools, which would duplicate NEXUS's 119 skills, policy engine and voice. Its own
README says safety needs a frontier cloud model, while NEXUS is local-first.

Building the engine inside NEXUS reuses the existing tools, approval engine, audit log, memory and panel, and
keeps working on Hyprland, KDE and macOS. We take Nod's best ideas, in our own code: policy enforced in code rather
than the prompt, untrusted-data labelling, learned skills that repair themselves, and a full action record.

Caveat: the local `qwen3:4b` is weak at long multi-step goals. Agent mode will work with it, but noticeably
better with a stronger model set as `agent_model` (a bigger local model, or an optional cloud model from #9).
