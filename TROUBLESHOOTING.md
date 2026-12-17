# Troubleshooting

Start with `nexus --diagnose` (or the Diagnostics page). Logs are in
`~/.local/state/nexus/logs/nexus.jsonl`, one JSON object per line:
`jq 'select(.level=="ERROR")' ~/.local/state/nexus/logs/nexus.jsonl`.
Every line of one request shares a `trace` ID.

## Slow replies (about 10 s per tool action)

Diagnostics shows **"loaded models … [CPU]"**. The Arch `ollama` package is built
without CUDA, so the RTX 3050 is unused. Fix (needs sudo):

```fish
sudo pacman -S ollama-cuda
sudo systemctl restart ollama
~/NEXUS/.venv/bin/nexus --benchmark   # "models loaded on" should now say GPU
```

`qwen3:1.7b` (about 1.4 GB) plus `nomic-embed-text` fit in 4 GB VRAM. Vision
(`gemma3:4b`) unloads the chat model first (`vision.unload_chat_model`).

## Other symptoms

| Symptom | Cause / fix |
|---|---|
| `ollama unavailable` | `systemctl status ollama`; check `ai.base_url` |
| `model not installed` | `ollama pull qwen3:1.7b`, or choose an installed model in Settings → AI models |
| Model says it did something but nothing happened | It shouldn't, because such claims are withdrawn and annotated. If you see one, the log line `Unverified action claim` has the trace; please report it. A larger model (`llama3.2:3b`) is more reliable |
| Wake word not detected | Speak "Nexus" clearly at the start. Raise `voice.audio.vad_sensitivity`. Add how whisper hears you to `voice.wakeword.aliases` (the log shows `Ignored speech (no wake word): '…'` at DEBUG level) |
| Wakes on its own / hears itself | Lower `vad_sensitivity`. Use headphones, or turn off `voice.barge_in` |
| `voice unavailable: whisper.cpp is not available` | Check `voice.stt.executable` / `model_path` (`nexus --diagnose`) |
| No speech output | `voice.tts.voice_path` must point to a Piper `.onnx` with its `.onnx.json` next to it; also check `wpctl status` |
| Wrong microphone | Settings → Voice → input device |
| Window not placed middle-left / not floating | Needs Hyprland IPC (`HYPRLAND_INSTANCE_SIGNATURE` set). The log says `Window placement failed: …`. Hyprland ≥ 0.55 uses the Lua dispatcher API, which is detected automatically |
| `qt.qpa.services: Failed to register with host portal` | Harmless: there is no `nexus.desktop` file for the XDG portal |
| Blank or black window | Try `ui.graphics_api = "opengl"` or `"software"`. Diagnostics shows the renderer in use |
| `NEXUS is already running` | `nexus --toggle` shows it. Otherwise `pgrep -af nexus` |
| `type_text` unavailable | `sudo pacman -S wtype` |
| `ConfigError: …` | Fix the named key in `~/.config/nexus/config.toml` |
| Approval card never appears in text mode | Text mode asks in the terminal: `Allow? [y/N]` |

## Resetting

- Conversations: Conversation page → *Delete all history*.
- Memories: Memory page → *Export*, then *Clear all*.
- Settings: delete `~/.config/nexus/config.toml`.
- Everything: stop NEXUS, then remove `~/.local/share/nexus/nexus.db`.
