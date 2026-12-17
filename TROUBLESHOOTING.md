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
| Hears itself / answers its own reply | Should not happen: echo cancellation + a playback gate + a transcript check (`nexus/voice/echo.py`). Check the Activity tab: **echo** should say *echo cancellation on …*. The log shows `Ignored own voice: '…'` when the last line of defence caught something. If it still happens, set `voice.barge_in = false` (mic muted while it talks) or use headphones |
| Can't interrupt it by voice | Your voice must be clearly louder than its own at the mic. Speak up, lower the volume, or press ■ / SUPER+Space |
| "echo: no echo cancellation" in Activity | `pw-cli`/`pactl` or PipeWire's echo-cancel module missing (`pipewire` provides it on Arch). The playback gate still works |
| Wakes on its own | Lower `voice.audio.vad_sensitivity`; add how whisper mis-hears to `voice.wakeword.aliases` only if needed |
| `voice unavailable: whisper.cpp is not available` | Check `voice.stt.executable` / `model_path` (`nexus --diagnose`) |
| No speech output | `voice.tts.voice_path` must point to a Piper `.onnx` with its `.onnx.json` next to it; also check `wpctl status` |
| Wrong microphone | Settings → Voice → input device |
| Window not placed middle-left / not floating | Needs Hyprland IPC (`HYPRLAND_INSTANCE_SIGNATURE` set). The log says `Window placement failed: …`. Hyprland ≥ 0.55 uses the Lua dispatcher API, which is detected automatically |
| `qt.qpa.services: Failed to register with host portal` | Harmless: there is no `nexus.desktop` file for the XDG portal |
| Blank or black window | Try `ui.graphics_api = "opengl"` or `"software"`. Diagnostics shows the renderer in use |
| `NEXUS is already running` | `nexus --toggle` shows it. Otherwise `pgrep -af nexus` |
| No capsule in the top bar | `quickshell` must be installed. `nexus` starts the shell only if none connects within 2.5 s. Start it by hand: `quickshell -p ~/NEXUS/nexus/ui/shell`. Its log: `quickshell log -p ~/NEXUS/nexus/ui/shell` |
| Capsule is a grey ring | The shell is running but NEXUS isn't. Start `nexus`; the capsule reconnects within 2 s |
| Capsule overlaps something in the top-right | Set `ui.shell_position = "top-left"` |
| Two capsules | Two shells are running: `pkill -f 'nexus/ui/shell'`, then start `nexus` again |
| Sidebar text box doesn't take typing | Click into it once. The sidebar takes keyboard focus on demand and gives it back when it closes |
| `type_text` unavailable | `sudo pacman -S wtype` |
| "Zen is open but wasn't started with remote control" | Zen was started before `nexus --setup-browser`, or by something that bypasses `~/.local/bin/zen-browser`. Close Zen completely (all windows) and reopen it |
| "remote control is still held by an earlier NEXUS run" | NEXUS crashed while connected. Zen keeps the session until it restarts, so restart Zen |
| `click_on_screen` / `mouse_click` unavailable | `yay -S wlrctl` |
| `click_on_screen` can't find the text | OCR only sees text, not icons. The error lists the visible text. Use a keyboard shortcut or `browser_click` for web pages |
| Draft email says "sign in first" | Log in to Gmail in Zen once |
| YouTube video opens but doesn't play | An ad or Zen's autoplay setting is in the way. Say "press k" or click play |
| `ConfigError: …` | Fix the named key in `~/.config/nexus/config.toml` |
| Approval card never appears in text mode | Text mode asks in the terminal: `Allow? [y/N]` |

## Resetting

- Conversation: sidebar → **+** (new conversation).
- Memories: say "what do you remember about me?", then "forget …". The old window (`nexus --window`) also has a Memory page with Export and Clear all.
- Settings: delete `~/.config/nexus/config.toml`.
- Everything: stop NEXUS, then remove `~/.local/share/nexus/nexus.db`.
