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
- **Type to it.** Use the floating widget or `nexus --text` in a terminal.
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
.venv/bin/nexus                 # floating widget + voice
.venv/bin/nexus --text          # terminal conversation
```

Floating widget shortcuts: **Ctrl+E** expand/compact · **Ctrl+Space** talk ·
**Esc** stop · **Ctrl+N** new conversation · **Ctrl+W** hide. Click the orb to
talk; drag the header to move the window.

Control a running instance, e.g. from Hyprland keybinds (`hyprland.lua`):

```lua
hl.bind("SUPER + N", hl.dsp.exec_cmd("~/NEXUS/.venv/bin/nexus --toggle"))
hl.bind("SUPER + SHIFT + N", hl.dsp.exec_cmd("~/NEXUS/.venv/bin/nexus --activate"))
```

Other commands: `--show`, `--hide`, `--activate` (listen now), `--cancel`,
`--status`, `--benchmark`, `--dump-config`, `--no-voice`, `--install-service`
(asks before changing anything), `--version`.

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
| [SECURITY.md](SECURITY.md) | Permission model, threat model, audit |
| [TROUBLESHOOTING.md](TROUBLESHOOTING.md) | Known errors and fixes |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Conventions, adding tools, tests |
