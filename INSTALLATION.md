# Installation (Arch Linux + Hyprland)

## Requirements

- Python ≥ 3.12 with `uv`
- Ollama running locally with a tool-capable model (`qwen3:1.7b` default).
  Optional: `nomic-embed-text` (semantic memory) and `gemma3:4b` (vision)
- whisper.cpp built with `whisper-cli` and `whisper-server`, plus a ggml model
  (`ggml-base.en.bin`)
- PipeWire (or anything PortAudio can use)
- Hyprland for desktop control and window placement. NEXUS still runs without
  it; desktop tools then report themselves unavailable.
- `grim` for screen capture; `notify-send` for desktop notifications

## Steps

```fish
cd ~/NEXUS
uv venv --python /usr/bin/python3.14 .venv        # skip if .venv exists
uv pip install --python .venv/bin/python -e '.[dev,voice,ui,vision,companion]'
ollama pull qwen3:4b-instruct; ollama pull nomic-embed-text; ollama pull qwen2.5-coder:3b; ollama pull gemma3:4b

# A Piper voice (any from https://huggingface.co/rhasspy/piper-voices)
mkdir -p ~/.local/share/nexus/voices; cd ~/.local/share/nexus/voices
curl -LO https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_GB/alan/medium/en_GB-alan-medium.onnx
curl -LO https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_GB/alan/medium/en_GB-alan-medium.onnx.json

# The Kokoro voice (the default; ~340 MB). Without it NEXUS falls back to Piper.
mkdir -p kokoro; cd kokoro
for f in kokoro-v1.0.onnx voices-v1.0.bin
    curl -LO https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/$f
end

~/NEXUS/.venv/bin/nexus --diagnose
~/NEXUS/.venv/bin/nexus
```

## Recommended system packages (need sudo; NEXUS never installs them itself)

| Package | Why |
|---|---|
| `ollama-cuda` | Run models on the NVIDIA GPU instead of the CPU (largest speed-up) |
| `wtype` | Lets `type_text` type into other applications |
| `vulkan-tools` | Lets you check Vulkan if you set `ui.graphics_api = "vulkan"` |
| `kdeconnect` | Your phone: ring it, send links/files, texts; its notifications reach "what did I miss?" |
| `hyprlock` | "Lock the screen" |
| `brightnessctl`, `hyprsunset`, `bluez-utils`, `networkmanager` | Brightness, night light, Bluetooth, Wi-Fi (already on your system) |

OCR uses RapidOCR (ONNX, installed in the venv), so `tesseract` is not needed.

## Start with your session (optional)

```fish
~/NEXUS/.venv/bin/nexus --install-service     # shows the unit and asks first
~/NEXUS/.venv/bin/nexus --uninstall-service
```

Alternatively, add `hl.exec_cmd("~/NEXUS/.venv/bin/nexus")` to your Hyprland
autostart. Add the keybinds from README.md to toggle the window and talk.
