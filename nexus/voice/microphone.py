import logging

import numpy as np
import sounddevice as sd

from nexus.core.config import load_config

log = logging.getLogger(__name__)


class MicrophoneInput:
    """Capture mono 16-bit PCM audio for openWakeWord."""

    def __init__(self, device=None):
        self.settings = load_config().voice.wakeword
        self.device = device
        self.stream = None

    def start(self):
        if self.stream is not None:
            return

        self.stream = sd.InputStream(
            samplerate=self.settings.sample_rate,
            channels=1,
            dtype="int16",
            blocksize=self.settings.chunk_size,
            device=self.device,
        )
        self.stream.start()
        log.info("Microphone started")

    def read(self):
        if self.stream is None:
            raise RuntimeError("Microphone is not started")

        audio, overflowed = self.stream.read(
            self.settings.chunk_size
        )

        if overflowed:
            log.warning("Microphone audio buffer overflow")

        return np.ascontiguousarray(audio.reshape(-1))

    def stop(self):
        if self.stream is not None:
            try:
                self.stream.stop()
            finally:
                self.stream.close()
                self.stream = None
                log.info("Microphone stopped")

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.stop()
        return False
