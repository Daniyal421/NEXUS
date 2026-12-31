"""The single safe way NEXUS runs external programs.

Argument arrays only (no shell), bounded runtime and output, process-group
kill on timeout or cancellation, and a scrubbed environment.
"""

from __future__ import annotations

import asyncio
import os
import signal
from dataclasses import dataclass
from pathlib import Path

_SECRET_ENV = ("TOKEN", "SECRET", "PASSWORD", "API_KEY", "APIKEY", "CREDENTIAL", "PRIVATE")


@dataclass(slots=True)
class ProcessResult:
    argv: list[str]
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False
    truncated: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out


def clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not any(s in k.upper() for s in _SECRET_ENV)}
    if env.get("PULSE_SOURCE", "").startswith("nexus_"):
        del env["PULSE_SOURCE"]  # NEXUS's own echo-cancelled mic; launched apps use the user's default
    env.update(extra or {})
    return env


async def run(
    argv: list[str],
    *,
    cwd: Path | None = None,
    timeout: float = 30.0,
    max_output: int = 64_000,
    stdin: bytes | None = None,
    env: dict[str, str] | None = None,
) -> ProcessResult:
    if not argv or not all(isinstance(a, str) for a in argv):
        raise ValueError("argv must be a non-empty list of strings")
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=str(cwd) if cwd else None,
        stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env if env is not None else clean_env(),
        start_new_session=True,
    )

    def kill() -> None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    timed_out = False
    try:
        out, err = await asyncio.wait_for(proc.communicate(stdin), timeout)
    except TimeoutError:
        timed_out = True
        kill()
        out, err = await proc.communicate()
    except asyncio.CancelledError:
        kill()
        await proc.wait()
        raise

    truncated = len(out) > max_output or len(err) > max_output
    return ProcessResult(
        argv=argv,
        returncode=proc.returncode if proc.returncode is not None else -1,
        stdout=out[:max_output].decode(errors="replace"),
        stderr=err[: max_output // 4].decode(errors="replace"),
        timed_out=timed_out,
        truncated=truncated,
    )


def spawn_detached(argv: list[str], *, cwd: Path | None = None) -> int:
    """Start a GUI program that outlives NEXUS. Returns its PID."""
    import subprocess

    proc = subprocess.Popen(
        argv,
        cwd=str(cwd) if cwd else None,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        env=clean_env(),
    )
    return proc.pid


def die_with_parent() -> None:
    """``preexec_fn`` for helper servers NEXUS owns (speech engines, echo cancellation): the kernel
    stops them when NEXUS exits, even if it crashed or was killed, so none are left orphaned.
    Linux only; a no-op elsewhere."""
    try:
        import ctypes
        import signal

        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG
    except Exception:
        pass
