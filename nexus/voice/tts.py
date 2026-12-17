
import logging
import tempfile
import wave
from pathlib import Path

import numpy as np
import sounddevice as sd

from nexus.voice.chatterbox import ChatterboxEngine


log = logging.getLogger("nexus.voice.tts")


class NexusTTS:
    """Local speech synthesis and playback for NEXUS."""

    def __init__(self):
        self.engine = ChatterboxEngine()

    def speak(self, text, ui=None):
        text = str(text or "").strip()

        if not text:
            return False

        path = None

        try:
            with tempfile.NamedTemporaryFile(
                suffix=".wav",
                prefix="nexus-",
                delete=False,
            ) as temporary:
                path = Path(temporary.name)

            # Generate speech using the local Chatterbox engine.
            self.engine.generate(text, path)

            # Read the generated WAV file.
            with wave.open(str(path), "rb") as wav:
                channels = wav.getnchannels()
                sample_rate = wav.getframerate()
                sample_width = wav.getsampwidth()
                frames = wav.readframes(wav.getnframes())

            if sample_width != 2:
                raise RuntimeError(
                    f"Expected 16-bit PCM audio, got {sample_width * 8}-bit"
                )

            audio = np.frombuffer(frames, dtype=np.int16)

            if channels > 1:
                audio = audio.reshape(-1, channels)

            if audio.size == 0:
                raise RuntimeError("The generated audio is empty")

            # Update the orb before playback.
            if ui is not None:
                ui.set_state("speaking")

            # Convert to float audio and boost volume by 2x.
            # Clipping prevents samples from exceeding the valid audio range.
            audio = audio.astype(np.float32) / 32768.0
            audio = np.clip(audio * 2.0, -1.0, 1.0)

            sd.play(audio, samplerate=sample_rate, blocking=True)
            return True

        except Exception:
            log.exception("NEXUS speech failed")
            try:
                sd.stop()
            except Exception:
                pass
            return False

        finally:
            if ui is not None:
                try:
                    ui.set_level(0.0)
                    ui.set_state("thinking")
                except Exception:
                    log.exception("Failed to reset the NEXUS UI state.")

            if path is not None:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    log.exception("Failed to remove temporary audio file.")

    def close(self):
        self.engine.close()
