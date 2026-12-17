from pathlib import Path
import logging

import numpy as np
import onnxruntime as ort
import openwakeword
from openwakeword.model import Model

from nexus.core.config import load_config

log = logging.getLogger(__name__)


class WakewordDetector:
    """Configurable openWakeWord detector with optional CUDA inference."""

    def __init__(self):
        config = load_config()
        settings = config.voice.wakeword

        if settings.engine != "openwakeword":
            raise ValueError(
                f"Unsupported wake-word engine: {settings.engine}"
            )

        self.threshold = settings.threshold
        self.model_path = self._resolve_model_path(
            settings.model_path,
            config.project_dir,
        )

        if not self.model_path.is_file():
            raise FileNotFoundError(
                f"Wake-word model not found: {self.model_path}"
            )

        # Load using openWakeWord's own preprocessing pipeline.
        self.model = Model(
            wakeword_model_paths=[str(self.model_path)]
        )

        self.model_key = next(iter(self.model.models))
        self.gpu_enabled = False

        # openWakeWord 0.4.0 initializes its wake-word session on CPU.
        # Replace only the wake-word session if CUDA is available.
        if (
            settings.prefer_gpu
            and "CUDAExecutionProvider" in ort.get_available_providers()
        ):
            try:
                session = ort.InferenceSession(
                    str(self.model_path),
                    providers=[
                        "CUDAExecutionProvider",
                        "CPUExecutionProvider",
                    ],
                )
                self.model.models[self.model_key] = session
                self.gpu_enabled = (
                    "CUDAExecutionProvider" in session.get_providers()
                )
            except Exception:
                log.exception("CUDA initialization failed; using CPU")

        self.execution_providers = self.model.models[
            self.model_key
        ].get_providers()

        log.info(
            "Wake-word model %s loaded with %s",
            self.model_key,
            self.execution_providers,
        )

    @staticmethod
    def _resolve_model_path(configured_path, project_dir):
        if configured_path.startswith("package:"):
            filename = configured_path.removeprefix("package:")

            if not filename or Path(filename).name != filename:
                raise ValueError("Invalid packaged model filename")

            return (
                Path(openwakeword.__file__).resolve().parent
                / "resources"
                / "models"
                / filename
            )

        path = Path(configured_path).expanduser()

        if not path.is_absolute():
            path = Path(project_dir) / path

        return path.resolve()

    def predict(self, audio):
        """Process mono, 16-bit PCM audio sampled at 16 kHz."""
        samples = np.asarray(audio).reshape(-1)

        if samples.size == 0:
            return {}

        if samples.dtype != np.int16:
            samples = np.clip(
                samples, -32768, 32767
            ).astype(np.int16)

        predictions = self.model.predict(
            np.ascontiguousarray(samples)
        )

        return {
            name: float(np.asarray(score).reshape(-1)[0])
            for name, score in predictions.items()
        }

    def detected(self, audio):
        """Return (wake_detected, confidence_score)."""
        scores = self.predict(audio)
        score = scores.get(self.model_key, 0.0)
        return score >= self.threshold, score

    def reset(self):
        self.model.reset()
