
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np


class WhisperSTT:
    """Local speech-to-text using whisper.cpp."""

    def __init__(self, model_path=None, executable=None):
        home = Path.home()
        self.executable = Path(
            executable or home / "whisper.cpp/build/bin/whisper-cli"
        )
        self.model_path = Path(
            model_path or home / "whisper.cpp/models/ggml-base.en.bin"
        )

        if not self.executable.is_file():
            raise FileNotFoundError(
                f"Whisper executable not found: {self.executable}"
            )

        if not self.model_path.is_file():
            raise FileNotFoundError(
                f"Whisper model not found: {self.model_path}"
            )

    def transcribe(self, audio, sample_rate=16000):
        """Transcribe mono int16 PCM audio and return plain text."""
        samples = np.asarray(audio).reshape(-1)

        if samples.size == 0:
            return ""

        if samples.dtype == np.int16:
            samples = samples.astype(np.float32) / 32768.0
        else:
            samples = samples.astype(np.float32)

        samples = np.clip(samples, -1.0, 1.0)

        with tempfile.TemporaryDirectory(prefix="nexus-stt-") as tmp:
            wav_path = Path(tmp) / "command.wav"

            with wave.open(str(wav_path), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(sample_rate)
                pcm = (samples * 32767).astype("<i2")
                wav.writeframes(pcm.tobytes())

            result = subprocess.run(
                [
                    str(self.executable),
                    "-m", str(self.model_path),
                    "-f", str(wav_path),
                    "-nt",
                    "-np",
                    "-l", "en",
                ],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )

            if result.returncode != 0:
                raise RuntimeError(
                    "Whisper transcription failed:\n" + result.stderr[-2000:]
                )

            return " ".join(
                line.strip()
                for line in result.stdout.splitlines()
                if line.strip()
            )
