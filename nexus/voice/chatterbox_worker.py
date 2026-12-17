
import contextlib
import json
import logging
import sys
import time
import traceback
from pathlib import Path

import torch
import torchaudio
from chatterbox.tts_turbo import ChatterboxTurboTTS


logging.basicConfig(level=logging.WARNING, stream=sys.stderr)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
REFERENCE_AUDIO = PROJECT_ROOT / "models" / "voice" / "nexus_reference.wav"


def emit(data):
    sys.stdout.write(json.dumps(data) + "\n")
    sys.stdout.flush()


def main():
    device = "cuda" if torch.cuda.is_available() else "cpu"

    if not REFERENCE_AUDIO.is_file():
        raise FileNotFoundError(
            f"NEXUS reference voice file not found: {REFERENCE_AUDIO}"
        )

    print(
        f"[NEXUS voice] Loading Chatterbox Turbo on {device}",
        file=sys.stderr,
        flush=True,
    )

    with contextlib.redirect_stdout(sys.stderr):
        model = ChatterboxTurboTTS.from_pretrained(device=device)

        # Apply the custom reference voice once and reuse its conditionals.
        model.prepare_conditionals(str(REFERENCE_AUDIO))

    print(
        f"[NEXUS voice] Reference voice loaded: {REFERENCE_AUDIO}",
        file=sys.stderr,
        flush=True,
    )
    print(
        f"[NEXUS voice] Ready; sample rate={model.sr}",
        file=sys.stderr,
        flush=True,
    )

    for line in sys.stdin:
        try:
            request = json.loads(line)
            text = str(request.get("text", "")).strip()
            output_path = request.get("output_path")

            if not text:
                emit({"ok": False, "error": "Empty text"})
                continue

            if not output_path:
                emit({"ok": False, "error": "Missing output_path"})
                continue

            started = time.monotonic()

            with contextlib.redirect_stdout(sys.stderr):
                with torch.inference_mode():
                    # Uses the reference conditionals loaded above.
                    audio = model.generate(text)

            if audio.ndim == 1:
                audio = audio.unsqueeze(0)

            audio = audio.detach().float().cpu().clamp(-1.0, 1.0)

            torchaudio.save(
                output_path,
                audio,
                model.sr,
                encoding="PCM_S",
                bits_per_sample=16,
            )

            elapsed = time.monotonic() - started
            print(
                f"[NEXUS voice] Generated speech in {elapsed:.2f}s",
                file=sys.stderr,
                flush=True,
            )

            emit({
                "ok": True,
                "sample_rate": int(model.sr),
                "output_path": output_path,
            })

        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            emit({"ok": False, "error": str(exc)})


if __name__ == "__main__":
    main()
