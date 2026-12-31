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
import time
import wave
from pathlib import Path
from typing import Any

import httpx
import numpy as np

from nexus.core import process
from nexus.core.config import STTConfig
from nexus.core.process import die_with_parent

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

    name = "whisper.cpp"

    @property
    def available(self) -> bool:
        return self.cli.is_file() and os.access(self.cli, os.X_OK) and self.model.is_file()

    @property
    def running(self) -> bool:
        return self._url is not None

    @property
    def uses_gpu(self) -> bool:  # a CUDA/Vulkan/Metal build keeps the graphics card awake while loaded
        return any(k in str(self.cli).lower() for k in ("cuda", "vulkan", "metal", "hip"))

    async def start(self) -> None:
        if self._proc or not self.available or not self.server_exe.is_file():
            return
        port = _free_port()
        self._proc = await asyncio.create_subprocess_exec(
            str(self.server_exe), "-m", str(self.model), "--host", "127.0.0.1", "--port", str(port),
            "-t", str(self.config.threads), "-l", self.config.language, "-nt",
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, start_new_session=True,
            preexec_fn=die_with_parent,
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


class PhononSTT:
    """Phonon 2.5 by Fermion Research (https://github.com/fermionresearch/phonon).

    A ~160 MB speech model (derived from NVIDIA's Parakeet TDT 0.6B; weights CC-BY-4.0, code
    Apache-2.0) that runs on the CPU, so the graphics card stays free for the language model.
    ``fermion serve`` runs it behind a private Unix socket (no network port at all), keeping the
    model loaded. Names NEXUS has learned are passed as hotwords. whisper.cpp takes over if
    Phonon isn't installed or a request fails.
    """

    name = "Phonon 2.5"
    uses_gpu = False

    def __init__(self, config: STTConfig, fallback: WhisperSTT | None = None) -> None:
        self.config = config
        self.bin = Path(config.phonon_bin).expanduser()
        self.fallback = fallback
        self._proc: asyncio.subprocess.Process | None = None
        self._client: httpx.AsyncClient | None = None
        self._lock = asyncio.Lock()
        self._ready = False
        self._failures = 0
        self._last_use = 0.0
        self._recycling: asyncio.Task[None] | None = None

    @staticmethod
    def socket_path() -> Path:
        from nexus.core.paths import runtime_dir

        return runtime_dir() / "phonon.sock"

    @property
    def installed(self) -> bool:
        return self.bin.is_file() and os.access(self.bin, os.X_OK)

    @property
    def available(self) -> bool:
        return self.installed or bool(self.fallback and self.fallback.available)

    @property
    def running(self) -> bool:
        return self._ready

    async def start(self) -> None:
        if self.installed and self._proc is None:
            sock = self.socket_path()
            sock.unlink(missing_ok=True)
            env = {**os.environ, "HF_HUB_DISABLE_TELEMETRY": "1"}
            if _model_cached(self.config.phonon_model):
                env["HF_HUB_OFFLINE"] = "1"  # already downloaded: never touch the network
            self._proc = await asyncio.create_subprocess_exec(
                str(self.bin), "serve", self.config.phonon_model, "--unix-socket", str(sock),
                "--threads", str(self.config.phonon_threads),
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, start_new_session=True, env=env,
                preexec_fn=die_with_parent)
            self._client = httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=str(sock)),
                                             base_url="http://phonon", timeout=self.config.timeout_seconds)
            for _ in range(300):  # the first start downloads the model (~160 MB)
                await asyncio.sleep(0.2)
                if self._proc.returncode is not None:
                    break
                try:
                    if (await self._client.get("/health")).status_code == 200:
                        self._ready = True
                        log.info("Phonon (%s) ready", self.config.phonon_model)
                        break
                except httpx.HTTPError:
                    continue
            if not self._ready:
                log.warning("Phonon didn't start; using whisper.cpp")
                await self._stop_server()
        if not self._ready and self.fallback is not None:
            await self.fallback.start()

    async def _stop_server(self) -> None:
        self._ready = False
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
        self.socket_path().unlink(missing_ok=True)

    async def stop(self) -> None:
        await self._stop_server()
        if self.fallback is not None:
            await self.fallback.stop()

    @staticmethod
    def hotwords(prompt: str) -> list[str]:
        """Learned names and the wake word from whisper's prompt, as Phonon hotwords (25 at most)."""
        words: list[str] = []
        for w in prompt.replace(",", " ").replace(".", " ").split():
            w = w.strip("\"'()[]")
            if len(w) >= 3 and w.casefold() not in {x.casefold() for x in words}:
                words.append(w)
        return words[:25]

    async def _post(self, wav: bytes, prompt: str) -> str:
        assert self._client is not None
        data: dict[str, str] = {"model": self.config.phonon_model, "response_format": "json"}
        words = self.hotwords(prompt)
        files: list[tuple[str, Any]] = [("file", ("a.wav", wav, "audio/wav"))]
        files += [("hotwords", (None, w)) for w in words]
        r = await self._client.post("/v1/audio/transcriptions", data=data, files=files)
        r.raise_for_status()
        return clean_transcript(str(r.json().get("text", "")))

    async def transcribe(self, audio: np.ndarray, sample_rate: int = 16000, *, prompt: str = "") -> str:
        if np.asarray(audio).size < sample_rate * 0.25:
            return ""
        if self._ready and self._client is not None:
            wav = to_wav_bytes(audio, sample_rate)
            async with self._lock:
                try:
                    text = await self._post(wav, prompt)
                    self._failures = 0
                    self._last_use = time.monotonic()
                    self._maybe_recycle()
                    return text
                except (httpx.HTTPError, ValueError) as exc:
                    self._failures += 1
                    log.warning("Phonon request failed (%s)%s", exc, "; using whisper.cpp" if self.fallback else "")
                    if self._failures >= 3:  # keeps failing: restart it in the background
                        asyncio.get_running_loop().create_task(self._restart())
        if self.fallback is not None and self.fallback.available:
            return await self.fallback.transcribe(audio, sample_rate, prompt=prompt)
        raise RuntimeError("no speech recognition available (Phonon isn't running, whisper.cpp isn't installed)")

    async def _restart(self) -> None:
        self._failures = 0
        await self._stop_server()
        await self.start()

    RECYCLE_MB = 1300  # PyTorch's allocator keeps what long clips needed; ~970 MB when fresh
    RECYCLE_IDLE_S = 60.0

    def _server_mb(self) -> int:
        try:
            status = Path(f"/proc/{self._proc.pid}/status").read_text()  # type: ignore[union-attr]
            return int(status.split("VmRSS:")[1].split()[0]) // 1024
        except (AttributeError, OSError, IndexError, ValueError):
            return 0  # not Linux, or not running

    def _maybe_recycle(self) -> None:
        """Restart a bloated server once nobody has spoken for a minute (takes ~2 s, whisper covers)."""
        if self._recycling is not None or self._server_mb() < self.RECYCLE_MB:
            return

        async def later() -> None:
            try:
                while time.monotonic() - self._last_use < self.RECYCLE_IDLE_S:
                    await asyncio.sleep(self.RECYCLE_IDLE_S / 4)
                async with self._lock:
                    before = self._server_mb()
                    await self._restart()
                log.info("Restarted Phonon to give back memory (%d MB → %d MB)", before, self._server_mb())
            finally:
                self._recycling = None

        self._recycling = asyncio.get_running_loop().create_task(later())

    async def transcribe_file(self, path: Path) -> str:
        if self._ready and self._client is not None and path.suffix.lower() in (".wav", ".flac", ".ogg", ".opus", ".mp3", ".aiff"):
            async with self._lock:
                try:
                    r = await self._client.post("/v1/audio/transcriptions", data={"model": self.config.phonon_model, "response_format": "text"},
                                                files={"file": (path.name, path.read_bytes())}, timeout=600)
                    r.raise_for_status()
                    return " ".join(r.text.split())
                except httpx.HTTPError as exc:
                    log.warning("Phonon couldn't transcribe %s: %s", path.name, exc)
        if self.fallback is not None and self.fallback.available:
            return await self.fallback.transcribe_file(path)
        raise RuntimeError("no speech recognition available for files")


def _model_cached(model: str) -> bool:
    base = Path(os.environ.get("FERMION_CACHE_DIR") or Path.home() / ".cache" / "fermion") / "speech"
    want = {"phonon-2.5": "Phonon-2.5", "phonon-2.5-en": "Phonon-2.5-English", "phonon-2": "Phonon-2"}.get(model, "")
    return bool(want) and (base / f"FermionResearch__{want}").is_dir()


def make_stt(config: STTConfig) -> "WhisperSTT | PhononSTT":
    """The configured speech recogniser: Phonon (with whisper.cpp behind it) or whisper.cpp alone."""
    whisper = WhisperSTT(config)
    engine = config.engine.lower()
    if engine == "whisper":
        return whisper
    phonon = PhononSTT(config, fallback=whisper)
    if engine == "phonon" or phonon.installed:
        return phonon
    return whisper
