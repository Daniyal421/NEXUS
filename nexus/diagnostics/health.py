"""Startup and on-demand dependency health checks.

Every check is independent, time-bounded, and reports what it actually
observed. A missing component is reported, never fatal.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import shutil
import sqlite3
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

from nexus.core.config import NexusConfig
from nexus.core.state import HealthStatus


@dataclass(frozen=True, slots=True)
class CheckResult:
    name: str
    status: HealthStatus
    detail: str
    elapsed_ms: float = 0.0


async def _run(*argv: str, timeout: float = 5.0) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return -1, "timed out"
    return proc.returncode or 0, out.decode(errors="replace").strip()


async def check_python(config: NexusConfig) -> CheckResult:
    return CheckResult("python", HealthStatus.OK, f"{sys.version.split()[0]} ({sys.executable})")


async def check_ollama(config: NexusConfig) -> CheckResult:
    url = config.ai.base_url.rstrip("/") + "/api/tags"
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            response = await client.get(url)
            response.raise_for_status()
            models = [m["name"] for m in response.json().get("models", [])]
    except Exception as exc:
        return CheckResult("ollama", HealthStatus.UNAVAILABLE, f"{url}: {exc.__class__.__name__}")
    if config.ai.model in models:
        return CheckResult("ollama", HealthStatus.OK, f"model {config.ai.model} available ({len(models)} installed)")
    return CheckResult(
        "ollama",
        HealthStatus.DEGRADED,
        f"server up, but model {config.ai.model!r} is not installed; have: {', '.join(models) or 'none'}",
    )


async def check_whisper(config: NexusConfig) -> CheckResult:
    exe = Path(config.voice.stt.executable).expanduser()
    model = Path(config.voice.stt.model_path).expanduser()
    if not exe.is_file() or not os.access(exe, os.X_OK):
        return CheckResult("whisper", HealthStatus.UNAVAILABLE, f"executable missing: {exe}")
    if not model.is_file():
        return CheckResult("whisper", HealthStatus.UNAVAILABLE, f"model missing: {model}")
    return CheckResult("whisper", HealthStatus.OK, f"{exe.name} + {model.name}")


async def check_piper(config: NexusConfig) -> CheckResult:
    if importlib.util.find_spec("piper") is None:
        return CheckResult("piper", HealthStatus.UNAVAILABLE, "piper-tts not installed in this environment")
    voice = config.voice.tts.voice_path
    if not voice:
        return CheckResult("piper", HealthStatus.DEGRADED, "piper installed, no voice configured (voice.tts.voice_path)")
    path = Path(voice).expanduser()
    if not path.is_file() or not Path(str(path) + ".json").is_file():
        return CheckResult("piper", HealthStatus.UNAVAILABLE, f"voice or its .json missing: {path}")
    return CheckResult("piper", HealthStatus.OK, path.name)


async def check_voice(config: NexusConfig) -> CheckResult:
    """Load the voice NEXUS will actually speak with and synthesize a word (locally; no cloud
    credits spent). The first run may download Kitten's model (~90 MB)."""
    from nexus.voice.tts import ElevenLabsTTS, load_resilient, make_tts

    tts_cfg = config.voice.tts
    if not tts_cfg.enabled:
        return CheckResult("voice", HealthStatus.UNAVAILABLE, "speech output disabled (voice.tts.enabled)")
    uses_cloud = "elevenlabs" in (tts_cfg.engine, config.modes.cute.engine, config.modes.normal.engine)
    cloud_ok, cloud_why = ElevenLabsTTS(tts_cfg).available if uses_cloud else (False, "")
    loaded = await load_resilient(make_tts(tts_cfg))
    local = getattr(loaded, "local", loaded)
    if isinstance(loaded, ElevenLabsTTS) and not loaded._local_ok:
        return CheckResult("voice", HealthStatus.DEGRADED, "ElevenLabs ready, but no local backup voice could load")
    audio = await local.synthesize("Testing.")
    if not len(audio):
        return CheckResult("voice", HealthStatus.UNAVAILABLE, f"{type(local).__name__} produced no audio")
    name = type(loaded).__name__.removesuffix("TTS")
    local_name = type(local).__name__.removesuffix("TTS")
    wanted = tts_cfg.engine if tts_cfg.engine != "elevenlabs" else (tts_cfg.local_fallback or "kitten")
    detail = f"speaking with {name}" + (f" (backup {local_name})" if local is not loaded else "")
    status = HealthStatus.OK
    if local_name.lower() != wanted.lower():
        detail += f"; {wanted} didn't load, see the log"
        status = HealthStatus.DEGRADED
    if uses_cloud:
        detail += "; ElevenLabs ready" if cloud_ok else f"; ElevenLabs off: {cloud_why}"
        if not cloud_ok:
            status = HealthStatus.DEGRADED
    return CheckResult("voice", status, detail)


async def check_audio(config: NexusConfig) -> CheckResult:
    if importlib.util.find_spec("sounddevice") is None:
        return CheckResult("audio", HealthStatus.UNAVAILABLE, "sounddevice not installed")

    def probe() -> tuple[int, int, str]:
        import sounddevice as sd

        devices = sd.query_devices()
        inputs = sum(1 for d in devices if d["max_input_channels"] > 0)
        outputs = sum(1 for d in devices if d["max_output_channels"] > 0)
        try:
            default_in = sd.query_devices(kind="input")["name"]
        except Exception:
            default_in = "none"
        return inputs, outputs, default_in

    try:
        inputs, outputs, default_in = await asyncio.to_thread(probe)
    except Exception as exc:
        return CheckResult("audio", HealthStatus.UNAVAILABLE, str(exc))
    status = HealthStatus.OK if inputs and outputs else HealthStatus.DEGRADED
    return CheckResult("audio", status, f"{inputs} input / {outputs} output devices; default input: {default_in}")


async def check_gpu(config: NexusConfig) -> CheckResult:
    if not shutil.which("nvidia-smi"):
        return CheckResult("gpu", HealthStatus.UNAVAILABLE, "nvidia-smi not found; CPU only")
    code, out = await _run(
        "nvidia-smi", "--query-gpu=name,memory.used,memory.total", "--format=csv,noheader,nounits"
    )
    if code != 0 or not out:
        return CheckResult("gpu", HealthStatus.UNAVAILABLE, out or "nvidia-smi failed")
    name, used, total = (p.strip() for p in out.splitlines()[0].split(","))
    return CheckResult("gpu", HealthStatus.OK, f"{name}: {used}/{total} MiB VRAM used")


async def check_hyprland(config: NexusConfig) -> CheckResult:
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return CheckResult("hyprland", HealthStatus.UNAVAILABLE, "not running inside a Hyprland session")
    if not shutil.which("hyprctl"):
        return CheckResult("hyprland", HealthStatus.UNAVAILABLE, "hyprctl not found")
    code, out = await _run("hyprctl", "-j", "version")
    if code != 0:
        return CheckResult("hyprland", HealthStatus.UNAVAILABLE, out[:200])
    try:
        tag = json.loads(out).get("tag", "unknown")
    except json.JSONDecodeError:
        tag = "unknown"
    return CheckResult("hyprland", HealthStatus.OK, f"Hyprland {tag}")


async def check_kde(config: NexusConfig) -> CheckResult:
    """KDE Plasma session: KWin scripting reachable, plus the helpers the KDE backend uses."""
    from nexus.desktop.base import session_desktop

    if session_desktop() != "kde" and config.ui.desktop != "kde":
        return CheckResult("kde", HealthStatus.UNAVAILABLE, "not running inside a KDE Plasma session")
    from nexus.desktop.kwin import KWin

    kwin = KWin()
    try:
        desktops = await asyncio.wait_for(kwin.workspaces(), 5)
    except Exception as exc:
        return CheckResult("kde", HealthStatus.DEGRADED, f"KWin scripting not reachable: {exc}")
    finally:
        await kwin.stop()
    missing = [t for t in ("spectacle", "ydotool") if not shutil.which(t)]
    detail = f"KWin answers ({len(desktops)} virtual desktop(s))"
    if missing:
        return CheckResult("kde", HealthStatus.DEGRADED, detail + f"; missing: {', '.join(missing)}")
    return CheckResult("kde", HealthStatus.OK, detail + "; Spectacle and ydotool present")


async def check_qt(config: NexusConfig) -> CheckResult:
    if importlib.util.find_spec("PySide6") is None:
        return CheckResult("qt", HealthStatus.UNAVAILABLE, "PySide6 not importable from this interpreter")
    import PySide6

    return CheckResult("qt", HealthStatus.OK, f"PySide6 {PySide6.__version__}")


async def check_database(config: NexusConfig) -> CheckResult:
    path = config.paths.database
    if not path.exists():
        return CheckResult("database", HealthStatus.OK, f"will be created at {path}")

    def integrity() -> str:
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2) as conn:
            return conn.execute("PRAGMA quick_check").fetchone()[0]

    try:
        result = await asyncio.to_thread(integrity)
    except sqlite3.Error as exc:
        return CheckResult("database", HealthStatus.UNAVAILABLE, str(exc))
    status = HealthStatus.OK if result == "ok" else HealthStatus.DEGRADED
    return CheckResult("database", status, f"{path.name}: integrity {result}")


CHECKS: list[Callable[[NexusConfig], Awaitable[CheckResult]]] = [
    check_python,
    check_ollama,
    check_whisper,
    check_piper,
    check_voice,
    check_audio,
    check_gpu,
    check_hyprland,
    check_kde,
    check_qt,
    check_database,
]


async def run_checks(config: NexusConfig, *, timeout: float = 8.0) -> list[CheckResult]:
    from nexus.desktop.base import session_desktop

    desktop = session_desktop()
    skip = {"kde": {"check_hyprland", "check_qt"}, "hyprland": {"check_kde"}}.get(desktop, set())  # other desktop's parts

    async def timed(check: Callable[[NexusConfig], Awaitable[CheckResult]]) -> CheckResult:
        name = check.__name__.removeprefix("check_")
        limit = max(timeout, 120.0) if name == "voice" else timeout  # may download the voice model first
        start = time.perf_counter()
        try:
            result = await asyncio.wait_for(check(config), limit)
        except TimeoutError:
            result = CheckResult(name, HealthStatus.UNAVAILABLE, f"check timed out after {limit}s")
        except Exception as exc:
            result = CheckResult(name, HealthStatus.UNKNOWN, f"check crashed: {exc!r}")
        elapsed = (time.perf_counter() - start) * 1000
        return CheckResult(result.name, result.status, result.detail, elapsed)

    return list(await asyncio.gather(*(timed(c) for c in CHECKS if c.__name__ not in skip)))
