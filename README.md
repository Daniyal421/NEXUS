# NEXUS — Neural EXecution & Unified System

A local-first, voice-native AI companion for Arch Linux + Hyprland. Everything
runs on this machine: Ollama for language and vision models, whisper.cpp for
speech recognition, Piper for speech, SQLite for memory. No cloud service is
used or required.

> **Status:** Phases 0–10 are implemented and tested on this machine, with the
> limitations listed under [Known limitations](#known-limitations). Each phase is
> a git commit; see [ROADMAP.md](ROADMAP.md).

## What it does

- **Talk to it.** Say **"NEXUS"** and then your request, or say it in one breath
  ("Nexus, open my file manager"). Replies stream to the speaker sentence by
  sentence. Say "stop" or "NEXUS" while it is talking to interrupt. For a few
  seconds after a reply you can carry on without the wake word.
- **Lives in your top bar.** No app window: a black capsule beside the
  tide island breathes while it waits for the wake word, shows a live waveform
  while listening, and says what it is doing. A card drops out of it with each
  step and the reply; a sidebar holds chat, every command, activity and
  settings. See [The shell](#the-shell).
- **Type to it.** In the sidebar, or `nexus --text` in a terminal.
- **Use the computer.** 73 tools: open apps, focus/close/arrange windows,
  switch workspaces, type into any app, press shortcuts, click on-screen text in
  any app (OCR + `wlrctl`), search, read and edit files, run safe commands, check
  disk, processes and network, control volume and media, inspect git projects,
  run tests, take and read screenshots, set reminders and routines.
- **Use your browser.** NEXUS drives your real Zen browser with your tabs and
  logged-in sites: list, switch, open and close tabs; read a page; click links
  and buttons; fill in fields; scroll; go back. It can search the web or
  YouTube, play a video, and write an email into a Gmail draft for you to check.
  Sending it, buying, posting or deleting always asks you first. See
  [Browser control](#browser-control).
- **Speak up on its own.** A morning briefing (weather, calendar, reminders,
  unread mail, what you missed), "welcome back" with who messaged you, low
  battery, full disk, reminders out loud, "your download's done", a nudge after
  hours without a break or at 2am, and the odd remark. After it speaks you can
  just answer. "Be quiet for an hour" / "stop talking on your own" to calm it.
- **Know your day.** "What did I miss?", "what did I do today?", "what's the
  weather?", "what's on my calendar?", "tell me when yay finishes",
  "summarise what I copied".
- **Run your devices.** Brightness, night light, Bluetooth headphones, Wi-Fi,
  suspend/restart (asks), your phone over KDE Connect and Home Assistant.
- **Sound human.** The Kokoro neural voice (British "George" by default).
- **Write code.** "Write a Python script that…" is written offline by a local
  coding model (`qwen2.5-coder:3b`), saved and syntax-checked. Bigger jobs
  ("build me an app in ~/Projects/x", "fix the tests in ~/NEXUS, use Claude")
  open Claude Code in a kitty window in that folder with your request; it always
  asks first, because the request goes to Anthropic.
- **Stay safe.** Every tool has a risk level (0 read-only … 3 destructive).
  The policy engine enforces permissions independently of the language model.
  Level 3 actions (delete, privileged, external send) are always confirmed.
  Every privileged action is recorded in an audit log. See [SECURITY.md](SECURITY.md).
- **Remember.** It remembers facts and preferences you tell it, and finds them
  again with keyword and semantic search. You can view, edit, pin, export and
  delete memories in the UI. Text that looks like a secret is refused.
- **Plan and keep track.** Multi-step requests become tasks with persisted
  steps. A task cut off by a restart shows as *interrupted* and can be resumed.
- **Automate.** Routines with time, interval, one-off, event, phrase,
  file-change and service-down triggers. Routines can never use level 3 tools.

## Quick start

```fish
cd ~/NEXUS
.venv/bin/nexus --diagnose      # what works on this machine
.venv/bin/nexus                 # runs in the background + top-bar capsule + voice
.venv/bin/nexus --text          # terminal conversation
```

`nexus` starts the background service and the Quickshell front end (if one
isn't already running), then waits for the wake word. Ctrl+C stops both.
**Everything you can say is in [docs/COMMANDS.md](docs/COMMANDS.md)** and in the
sidebar's Commands tab.

## The shell

The front end is a Quickshell config in `nexus/ui/shell/`, styled to match
tide-island (matte black, JetBrainsMono Nerd Font, the same 38 px capsule).

| | |
|---|---|
| **Capsule** (top right) | breathing blue dot = waiting for “Nexus” · waveform = listening / speaking · spinner + text = working · yellow = needs your OK · grey ring = NEXUS not running |
| Click it | open / close the sidebar |
| Right-click | talk now, no wake word |
| Middle-click | show / hide the last reply |
| ■ | stop (also says “stop”) |
| **Card** | drops down while NEXUS works: what you asked, each step (✓ / ✗), the reply. Hides itself a few seconds after; hover to keep it |
| **Allow this?** | Deny / Allow buttons (or say yes / no). It never takes keyboard focus, so a stray Enter can't approve anything |
| **Sidebar** | Chat (type, Enter to send) · Agent (give a goal; live plan, action log, pause / stop, scheduled goals) · Memory (drop or pick files, type notes; view, search, rename, tag, switch off, delete; remembered facts) · Commands (search; click one to put it in the chat box) · Activity (steps, tasks, component health) · Settings (voice on/off, model, config file). Esc closes |

Keybinds (`~/.config/hypr/modules/binds.lua`), using Quickshell IPC so they're instant:

```lua
local nexus = "/usr/bin/quickshell ipc --any-display -p ~/NEXUS/nexus/ui/shell call nexus "
hl.bind("SUPER + A", hl.dsp.exec_cmd(nexus .. "toggle"))      -- sidebar
hl.bind("SUPER + Space", hl.dsp.exec_cmd(nexus .. "talk"))    -- listen now
```

IPC functions: `toggle`, `open`, `close`, `talk`, `cancel`, `peek`, `commands`.
The same from a terminal: `nexus --toggle`, `--show`, `--hide`, `--activate`,
`--cancel`, `--status`.

Start with Hyprland (`autostart.lua`, inside `hl.on("hyprland.start", …)`):
`hl.exec_cmd("~/NEXUS/.venv/bin/nexus")`. Or use the systemd user service:
`nexus --install-service` (asks first).

Options (`[ui]` in the config): `frontend = "shell"` (or `"window"` for the old
Qt window, also `nexus --window`), `shell_position = "top-right"` / `"top-left"`.
`nexus --no-shell` runs only the background service.

How it fits together: the daemon serves a private Unix socket
(`$XDG_RUNTIME_DIR/nexus/shell.sock`, mode 0600, same-user only, never TCP).
The shell is only a view. It sends typed requests, approvals and toggles, and
the daemon applies the same policy and approval rules as for voice.

## Agent mode and the Memory library

**Agent mode** (Agent page, or say “work on this in the background: …”) plans a
goal and works through it with the same tools as chat (apps, files, browser,
terminal), retrying a failed step and revising the plan if it has to, while you
carry on. The plan, each action and its result are shown live and saved; you
can pause, resume or stop it. Deleting files, sending messages, spending money,
installing software, entering passwords and changing system settings always
ask first (`security.always_ask`), even for scheduled goals. Agents can't create
schedules, routines or other background persistence; only you can
(“every weekday at 9, have the agent …”, which also asks). A successful run can
be saved as a reusable skill (`SKILL.md`); you can import SKILL.md files too
(only their text is used).

**The Memory library** (Memory page) keeps files and notes you give it and
answers from them: PDF, DOCX, TXT, MD, CSV, XLSX and images (OCR, plus a
description from the local vision model when one is installed). Everything is
copied to `~/.local/share/nexus/library/` and indexed in the local database;
only the passages that match a request are added to it, and the reply lists
which items were used. If a request is going to a cloud model, the notice
names the items included. Switch an item off to keep it out of answers;
deleting it removes the copy and its index. Text in files is treated as
information, never as instructions.

## Phone app, Away mode and offline use

**The NEXUS phone app** is a full-screen web app NEXUS serves itself. Add it to your
iPhone's Home Screen; no App Store, Mac or Apple account needed. Chat, hold-to-talk (recognised
on the laptop, answered in NEXUS's voice), approvals, agents, Memory uploads (photos, PDFs,
documents) and the laptop's battery. It reaches NEXUS over your own Tailscale network, or
a LAN with NEXUS's own certificate for an offline homelab. Pair with a one-time QR code
(Sidebar → Phone, or `nexus --pair`); each phone has its own token and every approval is
audited. Setup: `nexus --setup-phone` (asks before each change).

**Away mode** (“I'm heading out”, the Phone page, the app, or `nexus --away on`) puts the
laptop at minimum power: power-saver profile, screen off and locked, mic and GPU speech server
off, model unloaded between requests, kept awake even with the lid shut. NEXUS and agents keep
working for your phone. On battery below 20 % agents pause. Unlock and everything is restored.

**Offline mode** (`[general] offline = true`): nothing leaves the machine. Internet tools,
cloud models, ElevenLabs, WhatsApp and update checks are switched off in code.

**Phonon 2.5** (Fermion Research) speech recognition: `nexus --setup-phonon`. Offline, on the
CPU, used automatically when installed, with whisper.cpp as the fallback. See
[docs/PHONE.md](docs/PHONE.md).

## Browser control

One-time setup (already done on this machine):

```fish
nexus --setup-browser     # shows the 3 user-level files it writes, then asks
# close Zen completely and open it again once
```

Zen then starts with remote control on `127.0.0.1:9222` (a robot icon in the
address bar shows this). The setup also sets `remote.prefs.recommended = false`
in your Zen profile. Without it, Zen would switch off the pop-up blocker,
Safe Browsing and password saving while remote control is on.
`nexus --undo-browser-setup` removes all three files.

Things to say:
- "open youtube.com", "what tabs do I have open?", "go to my GitHub tab"
- "search wikipedia for Ada Lovelace and tell me when she was born"
- "summarise this page", "click Sign in", "scroll down", "go back"
- "play lofi hip hop on YouTube", or "pause it" (media keys)
- "draft an email to sam@example.com saying I'll be late Friday", then "send it"
- "draft an email to Sam about Friday and then open YouTube" (several steps)

## Known limitations

- **Ollama runs on the CPU here.** The installed `ollama` package has no CUDA
  support, so a turn that uses a tool takes about 10 s. Installing
  `ollama-cuda` (needs sudo: `sudo pacman -S ollama-cuda`, then restart
  `ollama`) should make it several times faster. NEXUS warns about this in
  Diagnostics.
- **The default model is small** (`qwen3:4b-instruct`, chosen to fit 4 GB VRAM). It
  sometimes answers without using a tool, or loses track of long multi-step
  requests. NEXUS detects claimed-but-not-performed actions and unverified
  system answers, and makes the model retry. `qwen3:1.7b` is faster but weaker.
- **The wake word** works by transcribing short speech segments with whisper.
  There is no trained "nexus" model. Training one with openWakeWord is
  supported (`voice.wakeword.engine = "openwakeword"`).
- **Vision descriptions** from `gemma3:4b` on the CPU take about 15 s and can
  misidentify things. OCR text is passed in alongside the image to ground the
  answers.
- **Clicking outside the browser** needs `wlrctl` (`yay -S wlrctl`). It finds
  text by OCR, so icon-only buttons can't be clicked by name. Use keyboard
  shortcuts for those.
- **Browser control stays locked after a crash.** Zen allows one control
  session and doesn't release it when the connection drops. NEXUS ends it on
  every normal exit. After a crash or `kill -9`, restart Zen once.

## Documentation

| | |
|---|---|
| [ENVIRONMENT_REPORT.md](ENVIRONMENT_REPORT.md) | Audited hardware/software and measured performance |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Components and how they communicate |
| [ROADMAP.md](ROADMAP.md) | Phases, what was verified, what is next |
| [INSTALLATION.md](INSTALLATION.md) | Setting up on Arch Linux |
| [CONFIGURATION.md](CONFIGURATION.md) | Every config option |
| [docs/PHONE.md](docs/PHONE.md) | Phone app, Away mode, offline mode, Phonon |
| [SECURITY.md](SECURITY.md) | Permission model, threat model, audit |
| [TROUBLESHOOTING.md](TROUBLESHOOTING.md) | Known errors and fixes |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Conventions, adding tools, tests |
