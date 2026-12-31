"""Coding: small files written by a local coder model, real projects handed to Claude Code.

The chat model (4B) is fine at deciding *what* to build but weak at writing it,
so code generation is delegated:

* ``write_code``      — one file (a script, a config, a small program), written
                        offline by ``coding.local_model``.
* ``code_with_claude`` — anything bigger (multi-file work, debugging a project,
                        "use Claude"): opens Claude Code in a terminal in the
                        project folder with the request as its first prompt. The
                        user watches and steers it there; Claude Code asks its
                        own permissions for every edit and command.
"""

from __future__ import annotations

import ast
import re
import shutil
import stat
import time
from pathlib import Path

from pydantic import Field

from nexus.ai.provider import ChatMessage, ProviderError, collect
from nexus.core import process
from nexus.security.policy import Assessment, PermissionDenied, RiskLevel
from nexus.security.secrets import contains_secret
from nexus.tools.base import Tool, ToolArgs, ToolResult

CODER_SYSTEM = """You are an expert programmer writing one file for a Linux (Arch, Hyprland, Wayland) user.
Output ONLY the complete file content: no explanations, no markdown fences, no commentary before or after.
Write clean, working, idiomatic code with brief comments where they help. Scripts get a proper shebang.
Never hard-code passwords, tokens or keys; read them from the environment if needed."""

EXT_LANG = {
    ".py": "Python", ".sh": "Bash", ".bash": "Bash", ".fish": "fish", ".js": "JavaScript", ".mjs": "JavaScript",
    ".ts": "TypeScript", ".rs": "Rust", ".go": "Go", ".c": "C", ".h": "C", ".cpp": "C++", ".lua": "Lua",
    ".html": "HTML", ".css": "CSS", ".json": "JSON", ".toml": "TOML", ".yaml": "YAML", ".yml": "YAML",
    ".qml": "QML", ".java": "Java", ".rb": "Ruby", ".md": "Markdown", ".sql": "SQL",
}

_FENCE = re.compile(r"^\s*```[\w+.-]*\s*\n(.*?)\n```\s*$", re.S)


def strip_fences(text: str) -> str:
    """Models often wrap the file in ``` fences (sometimes with chatter around them)."""
    text = text.strip("\n")
    m = _FENCE.match(text)
    if m:
        return m.group(1).rstrip() + "\n"
    blocks = re.findall(r"```[\w+.-]*\s*\n(.*?)\n```", text, re.S)
    if blocks:
        return max(blocks, key=len).rstrip() + "\n"
    return text.rstrip() + "\n"


def _write_target(s, raw: str) -> Path:
    path = s.policy.guard.resolve(raw)
    if s.policy.guard.is_sensitive(path):
        raise PermissionDenied(f"writing to credential locations is never allowed ({path})")
    return path


class WriteCode(Tool):
    name = "write_code"
    description = (
        "Write ONE code file (a script, small program, config) from a description, using the local coding model. "
        "Creates the file, or rewrites an existing one according to the instructions (a backup is kept). "
        "Call it straight away: the folders and files the code will work on don't need to exist or have anything in them. "
        "For whole projects, several files or debugging a project use code_with_claude instead."
    )
    category = "development"
    risk = RiskLevel.REVERSIBLE
    timeout = 240.0

    class Args(ToolArgs):
        path: str = Field(description="File to write, e.g. ~/scripts/rename_photos.py (extension sets the language)")
        instructions: str = Field(min_length=3, max_length=4000, description="What the code should do, in full detail")

    def available(self, services):
        if not services.models:
            return False, "no language model"
        return True, ""

    def assess(self, args, s):
        path = _write_target(s, args.path)
        if path.exists():
            return Assessment(RiskLevel.SENSITIVE, "rewrites an existing file (a backup is kept)")
        return Assessment(RiskLevel.REVERSIBLE, "creates a new file")

    def describe(self, args):
        return f"write {args.path}: {args.instructions[:80]}"

    async def run(self, args, ctx):
        s = ctx.services
        cfg = s.config.coding
        path = _write_target(s, args.path)
        if path.suffix.lower() in (".txt", ".csv", ".log", ".text"):
            return ToolResult.failure(f"{path.name} is plain text, not code: use create_file (or edit_file) with the exact content")
        if contains_secret(args.instructions):
            return ToolResult.failure("The instructions contain what looks like a secret; I won't put that in code.")
        heavy = s.config.ai.heavy_model  # a stronger model you set up for heavy jobs (local or cloud)
        model = heavy or cfg.local_model
        if not heavy and model not in s.models.installed_names():
            await s.models.refresh()
        if not heavy and model not in s.models.installed_names() and f"{model}:latest" not in s.models.installed_names():
            return ToolResult.failure(f"The coding model {model} isn't downloaded (ollama pull {model}). code_with_claude can do it instead.")

        language = EXT_LANG.get(path.suffix.lower(), "")
        existing = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else None
        if existing is not None and not heavy and existing.count("\n") > cfg.local_max_lines:
            return ToolResult.failure(f"{path.name} is too big for the local model ({existing.count(chr(10))} lines); use code_with_claude.")
        task = f"File: {path.name}" + (f" ({language})" if language else "") + f"\n\nWhat it must do:\n{args.instructions}"
        if existing is not None:
            task += f"\n\nCurrent content of the file, to be changed as instructed:\n{existing}"
        options = s.models.options(temperature=0.2, max_output_tokens=4096, keep_alive="2m", think=False)
        started = time.monotonic()
        try:
            out = await collect(s.models.provider.stream_chat(
                model, [ChatMessage("system", CODER_SYSTEM), ChatMessage("user", task)], options=options))
        except ProviderError as exc:
            return ToolResult.failure(f"The coding model failed: {exc}")
        code = strip_fences(out.text)
        if len(code.strip()) < 5:
            return ToolResult.failure("The coding model returned nothing usable.")
        if contains_secret(code):
            return ToolResult.failure("The generated code contains what looks like a secret; not written.")

        note = ""
        if path.suffix == ".py":
            try:
                ast.parse(code)
                note = "; Python syntax checks out"
            except SyntaxError as exc:
                note = f"; WARNING: Python syntax error on line {exc.lineno}: {exc.msg}"
        elif path.suffix in (".sh", ".bash") or code.startswith(("#!/bin/bash", "#!/usr/bin/env bash", "#!/bin/sh")):
            r = await process.run(["bash", "-n"], stdin=code.encode(), timeout=10)
            note = "; bash syntax checks out" if r.returncode == 0 else f"; WARNING: bash syntax error: {r.stderr.strip()[:200]}"
        backup = None
        if existing is not None:
            backup_dir = s.config.paths.cache_dir / "backups"
            backup_dir.mkdir(parents=True, exist_ok=True)
            backup = backup_dir / f"{path.name}.{int(time.time())}.bak"
            shutil.copy2(path, backup)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(code, encoding="utf-8")
        if code.startswith("#!"):
            path.chmod(path.stat().st_mode | stat.S_IXUSR)
        lines = code.count("\n")
        verb = "Rewrote" if existing is not None else "Wrote"
        return ToolResult.success(
            f"{verb} {path} ({lines} lines, {time.monotonic() - started:.0f} s){note}",
            {"path": str(path), "lines": lines, "backup": str(backup) if backup else None,
             "preview": "\n".join(code.splitlines()[:25])},
        )


TERMINALS = {
    # terminal: argv prefix to run a command with a working directory and title
    "kitty": lambda d, t: ["kitty", "--directory", d, "--title", t],
    "foot": lambda d, t: ["foot", f"--working-directory={d}", f"--title={t}"],
    "alacritty": lambda d, t: ["alacritty", "--working-directory", d, "--title", t, "-e"],
    "ghostty": lambda d, t: ["ghostty", f"--working-directory={d}", f"--title={t}", "-e"],
    "wezterm": lambda d, t: ["wezterm", "start", "--cwd", d, "--"],
    "konsole": lambda d, t: ["konsole", "--workdir", d, "-e"],
}


class CodeWithClaude(Tool):
    name = "code_with_claude"
    sends_out = True
    description = (
        "Hand a real coding job to Claude Code: building a project or app, changes across several files, "
        "debugging or refactoring an existing project, or whenever the user says 'use Claude'. Opens it in a "
        "terminal in the project folder with the request; the user follows along there. The request is sent "
        "to Anthropic, so the user is asked first."
    )
    category = "development"
    risk = RiskLevel.DESTRUCTIVE  # sends information externally → always confirmed
    timeout = 20.0

    class Args(ToolArgs):
        task: str = Field(min_length=3, max_length=6000, description="The full coding request, with every detail the user gave")
        directory: str = Field(description="The project folder, e.g. ~/Projects/weather-app (created if it doesn't exist)")

    def available(self, services):
        cfg = services.config.coding
        if not cfg.claude_enabled:
            return False, "disabled (coding.claude_enabled)"
        if not shutil.which(cfg.claude_command):
            return False, f"{cfg.claude_command} not installed"
        if cfg.terminal not in TERMINALS or not shutil.which(cfg.terminal):
            return False, f"terminal {cfg.terminal!r} not available"
        return True, ""

    def assess(self, args, s):
        _write_target(s, args.directory)
        return Assessment(RiskLevel.DESTRUCTIVE, f"sends your request to Anthropic (Claude Code) and lets it work in {args.directory}")

    def describe(self, args):
        return f"opens Claude Code in {args.directory} with: “{args.task[:100]}”"

    async def run(self, args, ctx):
        s = ctx.services
        cfg = s.config.coding
        if contains_secret(args.task):
            return ToolResult.failure("The request contains what looks like a secret; I won't send that out.")
        directory = _write_target(s, args.directory)
        if directory == Path.home() or directory in (Path("/"), Path("/etc"), Path("/usr")):
            return ToolResult.failure("Pick a project folder rather than the whole home directory.")
        created = not directory.exists()
        directory.mkdir(parents=True, exist_ok=True)
        claude = shutil.which(cfg.claude_command) or cfg.claude_command
        argv = [*TERMINALS[cfg.terminal](str(directory), "Claude Code · NEXUS"), claude, args.task]
        try:
            pid = process.spawn_detached(argv, cwd=directory)
        except OSError as exc:
            return ToolResult.failure(f"Couldn't open {cfg.terminal}: {exc}")
        where = f"{directory} (new folder)" if created else str(directory)
        return ToolResult.success(
            f"Claude Code just started in {where}. Nothing is built yet: it works in that terminal window and "
            "the user follows along and approves its edits there. Tell them it's underway; don't describe the result.",
            {"directory": str(directory), "pid": pid, "created": created},
        )
