# Installation (Arch Linux + Hyprland)

## Requirements already verified on the development machine
Python 3.14, `uv`, Ollama (service enabled), whisper.cpp built in `~/whisper.cpp`, PipeWire, Hyprland.

## Steps

```fish
cd ~/NEXUS
uv venv --python /usr/bin/python3.14 .venv        # skip if .venv exists
uv pip install --python .venv/bin/python -e '.[dev,voice]'
ollama pull qwen3:1.7b                             # default model
.venv/bin/nexus --diagnose
```

Optional, installed only when you choose to:
- `sudo pacman -S wtype` — keyboard input automation on Wayland (Phase 6)
- `sudo pacman -S tesseract tesseract-data-eng` — OCR (Phase 7)
- `sudo pacman -S vulkan-tools` — lets diagnostics probe Vulkan
- A Piper voice (Phase 3 adds a download helper)

NEXUS needs no root privileges and changes no system configuration.
