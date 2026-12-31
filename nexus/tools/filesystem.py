"""Filesystem tools. Every path goes through the PathGuard (allowed roots,
symlinks resolved); credential locations are always level 3 to read and
never writable."""

from __future__ import annotations

import asyncio
import fnmatch
import os
import shutil
import time
from datetime import datetime
from pathlib import Path

from pydantic import Field

from nexus.core import process
from nexus.security.policy import Assessment, PermissionDenied, RiskLevel
from nexus.tools.base import Tool, ToolArgs, ToolContext, ToolResult


def missing(path: Path, what: str = "file") -> str:
    """The error for a path that isn't there, with what *is* there, so the model can correct a
    guessed name instead of guessing again (most failed reads were invented file names)."""
    import difflib

    folder = path.parent
    while not folder.is_dir() and folder != folder.parent:
        folder = folder.parent
    try:
        names = sorted((e for e in folder.iterdir() if not e.name.startswith(".")),
                       key=lambda e: e.stat().st_mtime if e.exists() else 0, reverse=True)
    except OSError:
        return f"{path} is not a {what}"
    if folder != path.parent:
        return f"{path} is not a {what}: {path.parent} doesn't exist. {folder} has: " + ", ".join(e.name for e in names[:15])
    close = difflib.get_close_matches(path.name, [e.name for e in names], n=5, cutoff=0.45)
    if close:
        return f"{path} is not a {what}. Did you mean: " + ", ".join(close) + f" (in {folder})?"
    return f"{path} is not a {what}. Recent items in {folder}: " + ", ".join(e.name + ("/" if e.is_dir() else "") for e in names[:15])

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".cache", ".mypy_cache", ".tox", "build", "dist", ".local", ".steam", ".wine", ".var"}
MAX_READ = 200_000


def _fmt_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def _entry(p: Path) -> dict:
    try:
        st = p.stat()
    except OSError:
        return {"name": p.name, "type": "unreadable"}
    return {
        "name": p.name,
        "type": "dir" if p.is_dir() else "file",
        "size": _fmt_size(st.st_size) if p.is_file() else None,
        "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
    }


def _read_assess(args, s, field: str = "path") -> Assessment:
    path = s.policy.guard.resolve(getattr(args, field))
    if s.policy.guard.is_sensitive(path):
        return Assessment(RiskLevel.DESTRUCTIVE, f"{path} may contain credentials or keys")
    return Assessment(RiskLevel.READ_ONLY)


def _write_target(s, raw: str) -> Path:
    path = s.policy.guard.resolve(raw)
    if s.policy.guard.is_sensitive(path):
        raise PermissionDenied(f"writing to credential locations is never allowed ({path})")
    return path


class PathArgs(ToolArgs):
    path: str = Field(description="Absolute path, ~/… or relative to the home directory")


class ListDirectory(Tool):
    name = "list_directory"
    description = "List the contents of a directory (newest first)."
    category = "filesystem"

    class Args(PathArgs):
        show_hidden: bool = False

    def assess(self, args, s):
        return _read_assess(args, s)

    async def run(self, args, ctx):
        path = ctx.services.policy.guard.resolve(args.path)
        if not path.is_dir():
            return ToolResult.failure(missing(path, "directory"))
        entries = [p for p in path.iterdir() if args.show_hidden or not p.name.startswith(".")]
        entries.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)
        data = [_entry(p) for p in entries[:200]]
        return ToolResult.success(f"{len(entries)} entries in {path}" + (" (first 200 shown)" if len(entries) > 200 else ""), data)


class ReadFile(Tool):
    name = "read_file"
    description = "Read a text file. Use start_line/max_lines for large files."
    category = "filesystem"

    class Args(PathArgs):
        start_line: int = Field(1, ge=1)
        max_lines: int = Field(400, ge=1, le=4000)

    def assess(self, args, s):
        return _read_assess(args, s)

    async def run(self, args, ctx):
        path = ctx.services.policy.guard.resolve(args.path)
        if not path.is_file():
            return ToolResult.failure(missing(path))
        raw = path.open("rb").read(MAX_READ * 5)
        if b"\x00" in raw[:4096]:
            return ToolResult.failure(f"{path.name} looks like a binary file")
        lines = raw.decode(errors="replace").splitlines()
        chunk = lines[args.start_line - 1 : args.start_line - 1 + args.max_lines]
        text = "\n".join(chunk)[:MAX_READ]
        more = len(lines) > args.start_line - 1 + args.max_lines
        return ToolResult.success(
            f"{path} lines {args.start_line}-{args.start_line + len(chunk) - 1} of {len(lines)}" + (" (more available)" if more else ""),
            text,
        )


class SearchFiles(Tool):
    name = "search_files"
    description = "Find files or folders by name pattern (glob like '*.py' or a name fragment) under a directory."
    category = "filesystem"
    timeout = 40.0

    class Args(ToolArgs):
        pattern: str = Field(min_length=1, max_length=200)
        root: str = "~"
        directories_only: bool = False
        max_results: int = Field(50, ge=1, le=500)

    def assess(self, args, s):
        return _read_assess(args, s, "root")

    async def run(self, args, ctx):
        root = ctx.services.policy.guard.resolve(args.root)
        pattern = args.pattern if any(c in args.pattern for c in "*?[") else f"*{args.pattern}*"
        pattern = pattern.casefold()
        deadline = time.monotonic() + 30

        def walk() -> list[dict]:
            found: list[tuple[float, Path]] = []
            for dirpath, dirnames, filenames in os.walk(root):
                if time.monotonic() > deadline or ctx.cancel.is_set():
                    break
                dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
                names = dirnames if args.directories_only else dirnames + filenames
                for name in names:
                    if fnmatch.fnmatch(name.casefold(), pattern):
                        p = Path(dirpath) / name
                        try:
                            found.append((p.stat().st_mtime, p))
                        except OSError:
                            continue
                if len(found) >= args.max_results * 4:
                    break
            found.sort(reverse=True)
            return [{"path": str(p), **_entry(p)} for _, p in found[: args.max_results]]

        results = await asyncio.to_thread(walk)
        return ToolResult.success(f"{len(results)} matches for {args.pattern!r} under {root}", results)


class SearchText(Tool):
    name = "search_text"
    description = "Search inside text files for a string (case-insensitive) under a directory."
    category = "filesystem"
    timeout = 40.0

    class Args(ToolArgs):
        text: str = Field(min_length=2, max_length=200)
        root: str
        file_pattern: str = "*"
        max_results: int = Field(40, ge=1, le=200)

    def assess(self, args, s):
        return _read_assess(args, s, "root")

    async def run(self, args, ctx):
        root = ctx.services.policy.guard.resolve(args.root)
        if shutil.which("rg"):
            res = await process.run(
                ["rg", "-n", "-i", "-F", "--max-count", "5", "--max-filesize", "2M", "-g", args.file_pattern, "--", args.text, str(root)],
                timeout=30, max_output=40_000,
            )
            lines = res.stdout.splitlines()[: args.max_results]
            return ToolResult.success(f"{len(lines)} matching lines", lines)
        needle = args.text.casefold()

        def scan() -> list[str]:
            hits: list[str] = []
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
                for name in filenames:
                    if not fnmatch.fnmatch(name, args.file_pattern):
                        continue
                    p = Path(dirpath) / name
                    try:
                        if p.stat().st_size > 2_000_000:
                            continue
                        for i, line in enumerate(p.read_text(errors="ignore").splitlines(), 1):
                            if needle in line.casefold():
                                hits.append(f"{p}:{i}:{line.strip()[:200]}")
                                if len(hits) >= args.max_results:
                                    return hits
                    except OSError:
                        continue
            return hits

        hits = await asyncio.to_thread(scan)
        return ToolResult.success(f"{len(hits)} matching lines", hits)


class CreateFile(Tool):
    name = "create_file"
    description = "Create a NEW text file (fails if it already exists; use edit_file for existing files)."
    category = "filesystem"
    risk = RiskLevel.REVERSIBLE

    class Args(PathArgs):
        content: str = Field(max_length=500_000)

    def assess(self, args, s):
        _write_target(s, args.path)
        return Assessment(RiskLevel.REVERSIBLE, "creates a new file")

    def describe(self, args):
        return f"create {args.path} ({len(args.content)} characters)"

    def preview(self, args, s):
        return unified_diff("", args.content, Path(args.path).name)

    async def run(self, args, ctx):
        path = _write_target(ctx.services, args.path)
        if path.exists():
            return ToolResult.failure(f"{path} already exists; use edit_file")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as f:
            f.write(args.content)
        return ToolResult.success(f"Created {path}")



def unified_diff(old: str, new: str, name: str, context: int = 3) -> str:
    import difflib

    return "".join(difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True),
                                        f"a/{name}", f"b/{name}", n=context))

class EditFile(Tool):
    name = "edit_file"
    description = "Edit an existing text file by replacing an exact snippet (old_text must occur exactly once). A backup is kept."
    category = "filesystem"
    risk = RiskLevel.SENSITIVE

    class Args(PathArgs):
        old_text: str = Field(min_length=1)
        new_text: str

    def assess(self, args, s):
        _write_target(s, args.path)
        return Assessment(RiskLevel.SENSITIVE, "modifies an existing file")

    def describe(self, args):
        return f"edit {args.path}: replace {args.old_text[:60]!r} → {args.new_text[:60]!r}"

    def preview(self, args, s):
        path = _write_target(s, args.path)
        if not path.is_file():
            return ""
        text = path.read_text(encoding="utf-8", errors="replace")
        if text.count(args.old_text) != 1:
            return ""
        return unified_diff(text, text.replace(args.old_text, args.new_text, 1), path.name)

    async def run(self, args, ctx):
        path = _write_target(ctx.services, args.path)
        if not path.is_file():
            return ToolResult.failure(f"{path} does not exist")
        text = path.read_text(encoding="utf-8")
        count = text.count(args.old_text)
        if count != 1:
            return ToolResult.failure(f"old_text occurs {count} times; it must occur exactly once")
        backup_dir = ctx.services.config.paths.cache_dir / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup = backup_dir / f"{path.name}.{int(time.time())}.bak"
        shutil.copy2(path, backup)
        path.write_text(text.replace(args.old_text, args.new_text, 1), encoding="utf-8")
        return ToolResult.success(f"Edited {path} (backup: {backup})")


class MakeDirectory(Tool):
    name = "make_directory"
    description = "Create a directory (and parents)."
    category = "filesystem"
    risk = RiskLevel.REVERSIBLE
    Args = PathArgs

    def assess(self, args, s):
        _write_target(s, args.path)
        return Assessment(self.risk)

    async def run(self, args, ctx):
        path = _write_target(ctx.services, args.path)
        path.mkdir(parents=True, exist_ok=True)
        return ToolResult.success(f"Directory ready: {path}")


class MovePath(Tool):
    name = "move_path"
    description = "Move or rename a file or directory (will not overwrite)."
    category = "filesystem"
    risk = RiskLevel.SENSITIVE

    class Args(ToolArgs):
        source: str
        destination: str

    def assess(self, args, s):
        _write_target(s, args.source)
        _write_target(s, args.destination)
        return Assessment(self.risk, "moves/renames files")

    async def run(self, args, ctx):
        src = _write_target(ctx.services, args.source)
        dst = _write_target(ctx.services, args.destination)
        if not src.exists():
            return ToolResult.failure(f"{src} does not exist")
        if dst.is_dir():
            dst = dst / src.name
        if dst.exists():
            return ToolResult.failure(f"{dst} already exists")
        shutil.move(str(src), str(dst))
        return ToolResult.success(f"Moved {src} → {dst}")


class TrashPath(Tool):
    name = "delete_path"
    description = "Delete a file or directory by moving it to the desktop trash (recoverable)."
    category = "filesystem"
    risk = RiskLevel.DESTRUCTIVE
    Args = PathArgs

    def available(self, s):
        return (shutil.which("gio") is not None, "gio (glib2) not installed; trash unavailable")

    def assess(self, args, s):
        path = _write_target(s, args.path)
        if path == Path.home() or path in s.policy.guard.roots:
            raise PermissionDenied("refusing to delete an allowed root directory")
        return Assessment(RiskLevel.DESTRUCTIVE, "deletes files (moved to trash)")

    async def run(self, args, ctx):
        path = _write_target(ctx.services, args.path)
        if not path.exists():
            return ToolResult.failure(f"{path} does not exist")
        res = await process.run(["gio", "trash", "--", str(path)], timeout=30)
        if not res.ok or path.exists():
            return ToolResult.failure(res.stderr.strip() or "trash failed")
        return ToolResult.success(f"Moved {path} to the trash")
