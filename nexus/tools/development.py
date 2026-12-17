"""Development tools: project discovery, git status, dependency checks, tests."""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import tomllib
from datetime import datetime
from pathlib import Path

from pydantic import Field

from nexus.core import process
from nexus.security.policy import Assessment, RiskLevel
from nexus.tools.base import Tool, ToolArgs, ToolResult
from nexus.tools.filesystem import SKIP_DIRS

MARKERS = {
    "pyproject.toml": "python", "setup.py": "python", "requirements.txt": "python",
    "package.json": "node", "Cargo.toml": "rust", "go.mod": "go", "pom.xml": "java",
    "build.gradle": "java", "CMakeLists.txt": "c/c++", "Makefile": "make", ".git": "git",
}


def _project_kind(path: Path) -> list[str]:
    return sorted({kind for marker, kind in MARKERS.items() if (path / marker).exists()})


class FindProjects(Tool):
    name = "find_projects"
    description = "Find software projects (git repos, Python/Node/Rust/… folders) under a directory, newest first."
    category = "development"
    timeout = 40.0

    class Args(ToolArgs):
        root: str = "~"
        language: str | None = Field(None, description="Optional filter, e.g. 'python'")
        max_depth: int = Field(4, ge=1, le=8)

    async def run(self, args, ctx):
        root = ctx.services.policy.guard.resolve(args.root)

        def scan() -> list[dict]:
            found = []
            base_depth = len(root.parts)
            root_kinds = _project_kind(root)
            if root_kinds and root_kinds != ["make"] and root != Path.home():
                # "~/NEXUS" itself is the project being asked about
                return [{"path": str(root), "kinds": root_kinds,
                         "modified": datetime.fromtimestamp(root.stat().st_mtime).strftime("%Y-%m-%d %H:%M")}]
            for dirpath, dirnames, _ in os.walk(root):
                p = Path(dirpath)
                dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
                if len(p.parts) - base_depth >= args.max_depth:
                    dirnames[:] = []
                kinds = _project_kind(p)
                if kinds and kinds != ["make"] and p != root:
                    if args.language and args.language.casefold() not in kinds:
                        continue
                    newest = max((f.stat().st_mtime for f in p.iterdir() if f.is_file()), default=p.stat().st_mtime)
                    found.append((newest, {"path": str(p), "kinds": kinds, "modified": datetime.fromtimestamp(newest).strftime("%Y-%m-%d %H:%M")}))
                    dirnames[:] = []  # don't descend into a project's subfolders
            found.sort(key=lambda x: x[0], reverse=True)
            return [d for _, d in found[:40]]

        projects = await asyncio.to_thread(scan)
        return ToolResult.success(f"{len(projects)} projects under {root}", projects)


class GitStatus(Tool):
    name = "inspect_git_status"
    description = "Git branch, changed files and recent commits for a repository."
    category = "development"

    class Args(ToolArgs):
        path: str

    def available(self, s):
        return (shutil.which("git") is not None, "git not installed")

    async def run(self, args, ctx):
        path = ctx.services.policy.guard.resolve(args.path)
        status = await process.run(["git", "-C", str(path), "status", "--porcelain=v1", "-b"], timeout=15)
        if not status.ok:
            return ToolResult.failure(status.stderr.strip() or "not a git repository")
        log = await process.run(["git", "-C", str(path), "log", "--oneline", "-8"], timeout=15)
        lines = status.stdout.splitlines()
        return ToolResult.success(
            f"{lines[0][3:] if lines else 'unknown branch'}; {len(lines) - 1} changed files",
            {"branch": lines[0][3:] if lines else "", "changes": lines[1:60], "recent_commits": log.stdout.splitlines()},
        )


def _python_requirements(path: Path) -> list[str]:
    reqs: list[str] = []
    pyproject = path / "pyproject.toml"
    if pyproject.is_file():
        try:
            data = tomllib.loads(pyproject.read_text())
            reqs += data.get("project", {}).get("dependencies", [])
            poetry = data.get("tool", {}).get("poetry", {}).get("dependencies", {})
            reqs += [k for k in poetry if k.lower() != "python"]
        except (tomllib.TOMLDecodeError, OSError):
            pass
    req_txt = path / "requirements.txt"
    if req_txt.is_file():
        reqs += [l.strip() for l in req_txt.read_text(errors="ignore").splitlines() if l.strip() and not l.startswith(("#", "-"))]
    names = []
    for r in reqs:
        m = re.match(r"^([A-Za-z0-9_.\-]+)", r)
        if m:
            names.append(m.group(1))
    return sorted(set(names), key=str.lower)


def _find_venv(path: Path) -> Path | None:
    for name in (".venv", "venv", "env", ".env"):
        py = path / name / "bin" / "python"
        if py.exists():
            return py
    return None


class CheckDependencies(Tool):
    name = "check_project_dependencies"
    description = "Inspect a project: languages, manifests, virtualenv, and (for Python/Node) which declared dependencies are not installed."
    category = "development"
    timeout = 60.0

    class Args(ToolArgs):
        path: str

    async def run(self, args, ctx):
        path = ctx.services.policy.guard.resolve(args.path)
        if not path.is_dir():
            return ToolResult.failure(f"{path} is not a directory")
        data: dict = {"path": str(path), "kinds": _project_kind(path)}
        if "python" in data["kinds"]:
            declared = _python_requirements(path)
            venv_py = _find_venv(path)
            data["declared"] = declared
            data["virtualenv"] = str(venv_py.parent.parent) if venv_py else None
            if venv_py and declared:
                r = await process.run([str(venv_py), "-m", "pip", "list", "--format=freeze"], timeout=40)
                if not r.ok and shutil.which("uv"):
                    r = await process.run(["uv", "pip", "list", "--python", str(venv_py), "--format=freeze"], timeout=40)
                installed = {l.split("==")[0].lower().replace("_", "-") for l in r.stdout.splitlines()}
                data["missing"] = [d for d in declared if d.lower().replace("_", "-") not in installed]
            elif declared:
                data["missing"] = "unknown: no virtualenv found"
        if "node" in data["kinds"]:
            import json

            try:
                pkg = json.loads((path / "package.json").read_text())
                deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
                data["node_missing"] = [d for d in deps if not (path / "node_modules" / d).exists()]
            except (OSError, ValueError):
                pass
        missing = data.get("missing")
        summary = f"{path.name}: {', '.join(data['kinds']) or 'no recognised project files'}"
        if isinstance(missing, list):
            summary += f"; {len(missing)} missing Python deps"
        return ToolResult.success(summary, data)


class RunTests(Tool):
    name = "run_tests"
    description = "Detect and run a project's test suite (pytest, npm test, cargo test, go test, make test)."
    category = "development"
    risk = RiskLevel.SENSITIVE
    timeout = 610.0

    class Args(ToolArgs):
        path: str
        timeout_seconds: float = Field(300, ge=10, le=600)

    def _command(self, path: Path) -> list[str] | None:
        if (path / "pyproject.toml").exists() or (path / "pytest.ini").exists() or (path / "tests").is_dir():
            py = _find_venv(path)
            return [str(py), "-m", "pytest", "-q"] if py else (["pytest", "-q"] if shutil.which("pytest") else None)
        if (path / "package.json").exists():
            return ["npm", "test", "--silent"]
        if (path / "Cargo.toml").exists():
            return ["cargo", "test"]
        if (path / "go.mod").exists():
            return ["go", "test", "./..."]
        if (path / "Makefile").exists():
            return ["make", "test"]
        return None

    def assess(self, args, s):
        path = s.policy.guard.resolve(args.path)
        cmd = self._command(path)
        return Assessment(RiskLevel.SENSITIVE, f"executes the project's own code: {' '.join(cmd) if cmd else 'no test runner found'}")

    async def run(self, args, ctx):
        path = ctx.services.policy.guard.resolve(args.path)
        cmd = self._command(path)
        if not cmd:
            return ToolResult.failure("No test runner detected")
        r = await process.run(cmd, cwd=path, timeout=args.timeout_seconds, max_output=200_000)
        tail = (r.stdout + "\n" + r.stderr).strip()[-6000:]
        data = {"command": " ".join(cmd), "exit_code": r.returncode, "output_tail": tail}
        if r.timed_out:
            return ToolResult.failure("tests timed out", data)
        return ToolResult(r.returncode == 0, "tests passed" if r.returncode == 0 else f"tests failed (exit {r.returncode})", data)
