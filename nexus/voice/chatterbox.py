
import json
import logging
import os
import subprocess
import threading
from pathlib import Path


log = logging.getLogger("nexus.voice.chatterbox")

PROJECT_ROOT = Path(__file__).resolve().parents[2]
VOICE_PYTHON = PROJECT_ROOT / ".venv-voice" / "bin" / "python"
WORKER_MODULE = "nexus.voice.chatterbox_worker"

DEFAULT_REFERENCE = (
    PROJECT_ROOT / "models" / "chatterbox" / "nexus_reference.wav"
)


class ChatterboxEngine:
    """Persistent local Chatterbox Turbo synthesis worker."""

    def __init__(self):
        self.process = None
        self.lock = threading.Lock()

        self.reference_audio = Path(
            os.environ.get(
                "NEXUS_VOICE_REFERENCE",
                str(DEFAULT_REFERENCE),
            )
        )

    def _start(self):
        if self.process is not None and self.process.poll() is None:
            return

        if not VOICE_PYTHON.is_file():
            raise RuntimeError(
                f"Voice Python environment not found: {VOICE_PYTHON}"
            )

        worker_file = (
            PROJECT_ROOT / "nexus" / "voice" / "chatterbox_worker.py"
        )

        if not worker_file.is_file():
            raise RuntimeError(
                f"Chatterbox worker not found: {worker_file}"
            )

        log.info("Starting Chatterbox Turbo worker.")

        self.process = subprocess.Popen(
            [
                str(VOICE_PYTHON),
                "-m",
                WORKER_MODULE,
            ],
            cwd=str(PROJECT_ROOT),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=None,
            text=True,
            bufsize=1,
        )

    def generate(self, text, output_path):
        text = str(text or "").strip()

        if not text:
            raise ValueError("Cannot synthesise empty text.")

        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        with self.lock:
            self._start()

            reference = (
                str(self.reference_audio)
                if self.reference_audio.is_file()
                else None
            )

            request = {
                "text": text,
                "output_path": str(output_path),
                "reference_audio": reference,
            }

            try:
                if self.process.stdin is None:
                    raise RuntimeError("Worker stdin is unavailable.")

                self.process.stdin.write(
                    json.dumps(request, ensure_ascii=False) + "\n"
                )
                self.process.stdin.flush()

                if self.process.stdout is None:
                    raise RuntimeError("Worker stdout is unavailable.")

                response_line = self.process.stdout.readline()

                if not response_line:
                    return_code = self.process.poll()
                    raise RuntimeError(
                        "Chatterbox worker closed its output unexpectedly "
                        f"(exit code: {return_code})."
                    )

                response = json.loads(response_line)

                if not response.get("ok"):
                    raise RuntimeError(
                        response.get("error", "Speech generation failed.")
                    )

                if not output_path.is_file():
                    raise RuntimeError(
                        "Worker reported success but created no audio file."
                    )

                log.info("Speech generated: %s", output_path)
                return response

            except Exception:
                self._stop_worker()
                raise

    def _stop_worker(self):
        process = self.process
        self.process = None

        if process is None:
            return

        if process.poll() is None:
            try:
                if process.stdin:
                    process.stdin.close()

                process.terminate()
                process.wait(timeout=3)

            except Exception:
                try:
                    process.kill()
                    process.wait(timeout=2)
                except Exception:
                    log.exception("Could not stop Chatterbox worker.")

    def close(self):
        with self.lock:
            self._stop_worker()
