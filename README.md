# NEXUS — Neural EXecution & Unified System

A local-first, voice-native AI companion for Arch Linux + Hyprland. All inference
runs locally (Ollama, whisper.cpp, Piper); nothing requires a cloud service.

> **Status: Phase 1 of 10 complete.** What works today is listed below. Anything
> not listed is not built yet. See [ROADMAP.md](ROADMAP.md).

## Works today

- `nexus --diagnose` — health checks for Python, Ollama + model, whisper.cpp,
  Piper, audio devices, NVIDIA GPU, Hyprland, PySide6 and the database.
- `nexus --text` — terminal conversation with the local model (default
  `qwen3:1.7b`) and the NEXUS persona. History persists across restarts.
- Hyprland app/window commands from the legacy agent: open/focus/close Zen,
  Firefox, Kitty and Thunar, and list windows.
- XDG config/data/log locations, layered TOML config, JSON-lines logs with
  secret redaction, a single-instance lock, and the typed event bus.

Experimental and not yet integrated (from before the restructure):
`python -m nexus.voice.command_listener` runs the voice loop with the
"Hey Jarvis" wake word, whisper.cpp and Chatterbox TTS (this needs the separate
`.venv-voice`). The Quickshell overlay is described in [docs/quickshell-overlay.md](docs/quickshell-overlay.md).

## Quick start

```fish
cd ~/NEXUS
.venv/bin/nexus --diagnose
.venv/bin/nexus --text
```

Other commands: `nexus --status`, `nexus --version`, `nexus --dump-config`.

## Documentation

| | |
|---|---|
| [ENVIRONMENT_REPORT.md](ENVIRONMENT_REPORT.md) | Audited hardware/software, risks, plan |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Components and how they communicate |
| [ROADMAP.md](ROADMAP.md) | Phases and progress |
| [INSTALLATION.md](INSTALLATION.md) | Setting up on Arch Linux |
| [CONFIGURATION.md](CONFIGURATION.md) | Every config option |
| [SECURITY.md](SECURITY.md) | Permission model and known gaps |
| [TROUBLESHOOTING.md](TROUBLESHOOTING.md) | Known errors and fixes |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Conventions and tests |
