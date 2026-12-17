"""whisper.cpp speech recognition.

Prefers a persistent ``whisper-server`` on 127.0.0.1 (model loaded once, ~3×
faster per utterance); falls back to ``whisper-cli`` per request.
"""

from __future__ import annotations

import asyncio
import io
import logging
import os
import socket
import wave
from pathlib import Path

import httpx
import numpy as np

from nexus.core import process
from nexus.core.config import STTConfig

log = logging.getLogger("nexus.voice.stt")


def to_wav_bytes(audio: np.ndarray, sample_rate: int = 16000) -> bytes:
    samples = np.asarray(audio).reshape(-1)
    if samples.dtype != np.int16:
        samples = (np.clip(samples.astype(np.float32), -1, 1) * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(samples.tobytes())
    return buf.getvalue()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


_NOISE = {"[blank_audio]", "[silence]", "(silence)", "[music]", "(music)", "[noise]", "you", "thank you.", "thanks for watching!", "[ silence ]", "."}


def clean_transcript(text: str) -> str:
    text = " ".join(text.split()).strip()
    if text.casefold() in _NOISE or (text.startswith("[") and text.endswith("]")) or (text.startswith("(") and text.endswith(")")):
        return ""
    return text


class WhisperSTT:
    def __init__(self, config: STTConfig) -> None:
        self.config = config
        self.cli = Path(config.executable).expanduser()
        self.server_exe = self.cli.with_name("whisper-server")
        self.model = Path(config.model_path).expanduser()
        self._proc: asyncio.subprocess.Process | None = None
        self._url: str | None = None
        self._client: httpx.AsyncClient | None = None
        self._lock = asyncio.Lock()

    @property
    def available(self) -> bool:
        return self.cli.is_file() and os.access(self.cli, os.X_OK) and self.model.is_file()

    async def start(self) -> None:
        if self._proc or not self.available or not self.server_exe.is_file():
            return
        port = _free_port()
        self._proc = await asyncio.create_subprocess_exec(
            str(self.server_exe), "-m", str(self.model), "--host", "127.0.0.1", "--port", str(port),
            "-t", str(self.config.threads), "-l", self.config.language, "-nt",
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, start_new_session=True,
        )
        self._client = httpx.AsyncClient(timeout=self.config.timeout_seconds)
        url = f"http://127.0.0.1:{port}"
        for _ in range(60):
            await asyncio.sleep(0.1)
            if self._proc.returncode is not None:
                break
            try:
                await self._client.get(url + "/")
                self._url = url
                log.info("whisper-server ready on %s", url)
                return
            except httpx.HTTPError:
                continue
        log.warning("whisper-server did not start; using whisper-cli per request")
        await self.stop()

    async def stop(self) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None
        if self._proc and self._proc.returncode is None:
            self._proc.terminate()
            try:
                await asyncio.wait_for(self._proc.wait(), 3)
            except TimeoutError:
                self._proc.kill()
        self._proc = None
        self._url = None

    async def transcribe(self, audio: np.ndarray, sample_rate: int = 16000, *, prompt: str = "") -> str:
        if not self.available:
            raise RuntimeError(f"whisper.cpp not available ({self.cli}, {self.model})")
        if np.asarray(audio).size < sample_rate * 0.25:
            return ""
        wav = to_wav_bytes(audio, sample_rate)
        async with self._lock:
            if self._url and self._client:
                try:
                    data = {"response_format": "json", "temperature": "0.0"}
                    if prompt:
                        data["prompt"] = prompt
                    r = await self._client.post(self._url + "/inference", files={"file": ("a.wav", wav, "audio/wav")}, data=data)
                    r.raise_for_status()
                    return clean_transcript(r.json().get("text", ""))
                except (httpx.HTTPError, ValueError) as exc:
                    log.warning("whisper-server request failed (%s); falling back to CLI", exc)
            return await self._cli(wav, prompt)

    async def _cli(self, wav: bytes, prompt: str) -> str:
        import tempfile

        with tempfile.NamedTemporaryFile(suffix=".wav", prefix="nexus-stt-") as f:
            f.write(wav)
            f.flush()
            argv = [str(self.cli), "-m", str(self.model), "-f", f.name, "-nt", "-np", "-l", self.config.language, "-t", str(self.config.threads)]
            if prompt:
                argv += ["--prompt", prompt]
            r = await process.run(argv, timeout=self.config.timeout_seconds)
        if not r.ok:
            raise RuntimeError(f"whisper-cli failed: {r.stderr[-300:]}")
        return clean_transcript(" ".join(r.stdout.split()))

    async def transcribe_file(self, path: Path) -> str:
        """Transcribe an audio file (wav/mp3/flac/ogg via whisper-cli's decoder)."""
        argv = [str(self.cli), "-m", str(self.model), "-f", str(path), "-nt", "-np", "-l", self.config.language, "-t", str(self.config.threads)]
        r = await process.run(argv, timeout=600, max_output=500_000)
        if not r.ok:
            raise RuntimeError(f"whisper-cli failed: {r.stderr[-300:]}")
        return " ".join(r.stdout.split())
