"""Sandboxed Python for calculations and data jobs.

The code runs under bubblewrap (Linux) or sandbox-exec (macOS) with no network, no access to your
home folder or other files, a private /tmp, a CPU-time, memory and output cap, and a timeout. If
no sandbox is available the tool isn't offered: NEXUS never runs generated code unsandboxed.
Files you name in ``inputs`` are copied in read-only; files the code writes to /work/out come back.
"""
from __future__ import annotations

import asyncio
import os
import platform
import shutil
import tempfile
from pathlib import Path

from pydantic import Field

from nexus.security.policy import Assessment, PermissionDenied, RiskLevel
from nexus.tools.base import Tool, ToolArgs, ToolResult

MAX_OUTPUT = 20_000
MAC_PROFILE = """(version 1)
(deny default)
(allow process-exec process-fork signal sysctl-read mach-lookup ipc-posix-shm)
(allow file-read-metadata)
(allow file-read* (subpath "/usr") (subpath "/System") (subpath "/Library") (subpath "/opt/homebrew")
       (subpath "/usr/local") (subpath "/private/var/db/dyld") (subpath "/private/var/db/timezone")
       (subpath "/private/etc") (subpath "/dev") (regex #"^/Applications/Xcode[^/]*\.app/")
       (subpath "{work}") (subpath "{python_prefix}"))
(allow file-write* (subpath "{work}/out") (subpath "{work}/tmp") (literal "/dev/null"))
(deny network*)
"""


def _python() -> str | None:
    # on macOS /usr/bin/python3 is only a stub that hands over to Xcode's Python: prefer a real one
    order = ("/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3") if platform.system() == "Darwin" \
        else ("/usr/bin/python3", "/opt/homebrew/bin/python3", "/usr/local/bin/python3")
    for cand in order:
        if os.access(cand, os.X_OK):
            return cand
    return shutil.which("python3")


def sandbox_kind() -> str | None:
    if platform.system() == "Linux" and shutil.which("bwrap"):
        return "bwrap"
    if platform.system() == "Darwin" and shutil.which("sandbox-exec"):
        return "sandbox-exec"
    return None


def build_command(kind: str, work: Path, python: str) -> list[str]:
    if kind == "bwrap":
        cmd = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--cap-drop", "ALL",
               "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
               "--symlink", "usr/lib", "/lib64", "--symlink", "usr/bin", "/sbin",
               "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
               "--ro-bind", str(work / "in"), "/work/in", "--bind", str(work / "out"), "/work/out",
               "--ro-bind", str(work / "main.py"), "/work/main.py", "--chdir", "/work/out",
               "--setenv", "HOME", "/tmp", "--setenv", "MPLBACKEND", "Agg", "--unsetenv", "DISPLAY",
               "--unsetenv", "WAYLAND_DISPLAY", "--unsetenv", "DBUS_SESSION_BUS_ADDRESS"]
        for etc in ("/etc/ld.so.cache", "/etc/localtime", "/etc/ssl", "/etc/ca-certificates", "/etc/fonts",
                    "/etc/matplotlibrc", "/etc/python3"):
            if os.path.exists(etc):
                cmd += ["--ro-bind", etc, etc]
        return cmd + [python, "-I", "/work/main.py"]
    prefix = str(Path(os.path.realpath(python)).parents[1])
    # the sandbox matches real paths (/var/folders… is really /private/var/folders…)
    profile = MAC_PROFILE.format(work=os.path.realpath(work), python_prefix=prefix)
    return ["sandbox-exec", "-p", profile, python, "-I", str(work / "main.py")]


def _limits() -> None:  # runs in the child before exec
    import resource

    resource.setrlimit(resource.RLIMIT_CPU, (60, 60))
    if platform.system() != "Darwin":  # on macOS an address-space cap makes Python abort at start
        try:
            resource.setrlimit(resource.RLIMIT_AS, (2 << 30, 2 << 30))
        except (ValueError, OSError):
            pass
    resource.setrlimit(resource.RLIMIT_FSIZE, (200 << 20, 200 << 20))


async def run_sandboxed(code: str, inputs: list[Path] | None = None, timeout: float = 60.0,
                        keep_outputs_in: Path | None = None) -> dict:
    kind, python = sandbox_kind(), _python()
    if not kind or not python:
        raise RuntimeError("no sandbox available (install bubblewrap) — NEXUS won't run code unsandboxed")
    with tempfile.TemporaryDirectory(prefix="nexus-py-") as tmp:
        work = Path(tmp)
        (work / "in").mkdir()
        (work / "out").mkdir()
        (work / "tmp").mkdir()
        for f in inputs or []:
            shutil.copy2(f, work / "in" / f.name)
        if kind == "sandbox-exec":  # no bind mounts on macOS: point /work/... at the real folders
            real = os.path.realpath(work)
            code = code.replace("/work/in", f"{real}/in").replace("/work/out", f"{real}/out")
        (work / "main.py").write_text(code, encoding="utf-8")
        cmd = build_command(kind, work, python)
        env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "TMPDIR": str(work / "tmp") if kind != "bwrap" else "/tmp"}
        proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                                                    stdin=asyncio.subprocess.DEVNULL, env=env, preexec_fn=_limits,
                                                    cwd=str(work / "out"))
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout)
            timed_out = False
        except asyncio.TimeoutError:
            proc.kill()
            out, err = await proc.communicate()
            timed_out = True
        produced = sorted(p.name for p in (work / "out").iterdir())
        saved = []
        if keep_outputs_in and produced:
            keep_outputs_in.mkdir(parents=True, exist_ok=True)
            for name in produced:
                src = work / "out" / name
                if src.is_file():
                    dst = keep_outputs_in / name
                    shutil.copy2(src, dst)
                    saved.append(str(dst))
    return {"exit": proc.returncode, "timed_out": timed_out, "stdout": out.decode(errors="replace")[:MAX_OUTPUT],
            "stderr": err.decode(errors="replace")[-MAX_OUTPUT // 2:], "files": saved or produced}


class RunPython(Tool):
    name = "run_python"
    description = ("Run a Python script in a locked sandbox (no internet, no access to the user's files) for maths, "
                   "statistics, data crunching, unit-heavy calculations or making a chart. print() the answer. Files listed "
                   "in inputs are readable at /work/in/<name>; files written to the current folder are saved to "
                   "~/Documents/NEXUS/python and listed in the result. numpy/matplotlib if installed.")
    category = "development"
    risk = RiskLevel.REVERSIBLE
    timeout = 90.0
    keywords = ("python", "statistics", "csv", "average", "median", "interest", "simulate")

    class Args(ToolArgs):
        code: str = Field(min_length=1, max_length=40_000)
        inputs: list[str] = Field(default_factory=list, max_length=10, description="files to give it (read-only copies)")

    def available(self, s):
        return (sandbox_kind() is not None and _python() is not None, "no sandbox (bubblewrap) is installed")

    def assess(self, args, s):
        if args.inputs:
            for f in args.inputs:
                if s.policy.guard.is_sensitive(s.policy.guard.resolve(f)):
                    raise PermissionDenied(f"{f} may hold secrets; it isn't given to scripts")
            return Assessment(RiskLevel.SENSITIVE, f"gives the sandboxed script copies of {len(args.inputs)} file(s)")
        return Assessment(RiskLevel.REVERSIBLE, "runs Python in a sandbox with no network and no access to your files")

    def describe(self, args):
        first = next((l for l in args.code.splitlines() if l.strip() and not l.lstrip().startswith("#")), "")[:80]
        return f"sandboxed Python: {first}" + (f" (+{len(args.inputs)} files)" if args.inputs else "")

    async def run(self, args, ctx):
        s = ctx.services
        files = []
        for f in args.inputs:
            p = s.policy.guard.resolve(f)
            if s.policy.guard.is_sensitive(p):
                return ToolResult.failure(f"{p.name} may hold secrets; it isn't given to scripts")
            if not p.is_file():
                return ToolResult.failure(f"not a file: {f}")
            if p.stat().st_size > 100 << 20:
                return ToolResult.failure(f"{p.name} is over 100 MB")
            files.append(p)
        keep = Path.home() / "Documents" / "NEXUS" / "python"
        try:
            res = await run_sandboxed(args.code, files, timeout=60, keep_outputs_in=keep)
        except RuntimeError as exc:
            return ToolResult.failure(str(exc))
        if res["timed_out"]:
            return ToolResult.failure("the script ran for over 60 s and was stopped", res)
        if res["exit"] != 0:
            return ToolResult.failure(f"the script failed (exit {res['exit']}): {res['stderr'][-1500:]}", res)
        summary = res["stdout"].strip()[:3000] or "(no output; print() the answer)"
        if res["files"]:
            summary += "\nSaved: " + ", ".join(res["files"])
        return ToolResult.success(summary, res)
