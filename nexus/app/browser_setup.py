"""One-time, reversible setup so NEXUS can control Zen (``nexus --setup-browser``).

Writes three user-level files, each marked as managed by NEXUS:

1. ``~/.local/bin/zen-browser``: wrapper that starts Zen with
   ``--remote-debugging-port`` (127.0.0.1 only). ``~/.local/bin`` comes first in
   PATH, so keybinds that run ``zen-browser`` pick it up.
2. ``~/.local/share/applications/zen.desktop``: launcher override that runs the
   wrapper (app menus, xdg-open, links from other apps).
3. ``user.js`` in each Zen profile: ``remote.prefs.recommended = false``.
   Without it, Zen applies "automation" preferences while remote control is on
   (pop-up blocker, Safe Browsing, password saving and crash restore all
   switched off), which is wrong for a browser people use every day.

Nothing outside the home directory is touched. ``--undo-browser-setup``
removes exactly what was added.
"""

from __future__ import annotations

import configparser
import os
import shutil
import stat
import sys
from pathlib import Path

MARK = "Managed by NEXUS"
PREF_LINE = 'user_pref("remote.prefs.recommended", false); // ' + MARK + ": keep normal browser protections under remote control"
SYSTEM_DESKTOP = Path("/usr/share/applications/zen.desktop")


def _home() -> Path:
    return Path.home()


def wrapper_path() -> Path:
    return _home() / ".local/bin/zen-browser"


def desktop_path() -> Path:
    data = Path(os.environ.get("XDG_DATA_HOME") or _home() / ".local/share")
    return data / "applications/zen.desktop"


def _system_executable() -> str | None:
    """zen-browser on PATH, skipping our own wrapper."""
    own = wrapper_path().resolve()
    for d in os.environ.get("PATH", "").split(os.pathsep):
        candidate = Path(d) / "zen-browser"
        if candidate.is_file() and os.access(candidate, os.X_OK) and candidate.resolve() != own:
            return str(candidate)
    for fallback in ("/opt/zen-browser-bin/zen-bin", "/usr/bin/zen-browser"):
        if Path(fallback).exists():
            return fallback
    return None


def profile_dirs() -> list[Path]:
    out: list[Path] = []
    for root in (_home() / ".config/zen", _home() / ".zen"):
        ini = root / "profiles.ini"
        if not ini.is_file():
            continue
        cp = configparser.ConfigParser(interpolation=None)
        cp.optionxform = str  # type: ignore[assignment]
        cp.read(ini)
        for section in cp.sections():
            if not section.startswith("Profile") or "Path" not in cp[section]:
                continue
            p = cp[section]["Path"]
            path = root / p if cp[section].get("IsRelative", "1") == "1" else Path(p)
            if path.is_dir() and path not in out:
                out.append(path)
    return out


def _wrapper_text(exe: str, port: int) -> str:
    return (
        "#!/bin/sh\n"
        f"# {MARK} (`nexus --undo-browser-setup` removes this file).\n"
        f"# Starts Zen with remote control on 127.0.0.1:{port} so NEXUS can work with your tabs.\n"
        f'exec {exe} --remote-debugging-port {port} "$@"\n'
    )


def _desktop_text(port: int) -> str | None:
    if not SYSTEM_DESKTOP.is_file():
        return None
    wrapper = str(wrapper_path())
    lines = []
    for line in SYSTEM_DESKTOP.read_text(encoding="utf-8").splitlines():
        if line.startswith("Exec="):
            parts = line[5:].split(" ", 1)
            line = "Exec=" + wrapper + (" " + parts[1] if len(parts) > 1 else "")
        lines.append(line)
        if line.strip() == "[Desktop Entry]":
            lines.append(f"# {MARK}: runs {wrapper} so Zen starts with remote control (port {port}).")
    return "\n".join(lines) + "\n"


def _is_ours(path: Path) -> bool:
    try:
        return MARK in path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def plan(port: int) -> list[str]:
    steps = []
    w = wrapper_path()
    steps.append(f"write {w} (wrapper: zen-browser --remote-debugging-port {port})" if not w.exists() or _is_ours(w) else f"SKIP {w}: a file not made by NEXUS is already there")
    d = desktop_path()
    if not SYSTEM_DESKTOP.is_file():
        steps.append(f"SKIP {d}: {SYSTEM_DESKTOP} not found")
    else:
        steps.append(f"write {d} (launcher override that runs the wrapper)" if not d.exists() or _is_ours(d) else f"SKIP {d}: your own override already exists")
    for prof in profile_dirs():
        steps.append(f"add to {prof / 'user.js'}: remote.prefs.recommended = false (keeps pop-up blocker, Safe Browsing, password saving on)")
    return steps


def setup(port: int = 9222, *, assume_yes: bool = False) -> int:
    exe = _system_executable()
    if exe is None:
        print("Zen browser (zen-browser) was not found.", file=sys.stderr)
        return 1
    print("NEXUS browser setup will:")
    for step in plan(port):
        print("  -", step)
    print("Nothing outside your home folder changes. Undo with: nexus --undo-browser-setup")
    try:
        answer = "y" if assume_yes else input("Proceed? [y/N] ").strip().lower()
    except EOFError:
        answer = ""
    if answer not in ("y", "yes"):
        print("Cancelled; nothing changed.")
        return 1

    w = wrapper_path()
    if not w.exists() or _is_ours(w):
        w.parent.mkdir(parents=True, exist_ok=True)
        w.write_text(_wrapper_text(exe, port), encoding="utf-8")
        w.chmod(w.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    d = desktop_path()
    text = _desktop_text(port)
    if text and (not d.exists() or _is_ours(d)):
        d.parent.mkdir(parents=True, exist_ok=True)
        d.write_text(text, encoding="utf-8")
    for prof in profile_dirs():
        uj = prof / "user.js"
        current = uj.read_text(encoding="utf-8") if uj.exists() else ""
        if "remote.prefs.recommended" not in current:
            uj.write_text(current + ("" if not current or current.endswith("\n") else "\n") + PREF_LINE + "\n", encoding="utf-8")
    print("Done. Close Zen completely and open it again once; from then on NEXUS can use your tabs.")
    print("(A robot icon in Zen's address bar shows when remote control is active.)")
    return 0


def undo() -> int:
    removed = []
    for path in (wrapper_path(), desktop_path()):
        if path.exists() and _is_ours(path):
            path.unlink()
            removed.append(str(path))
    for prof in profile_dirs():
        uj = prof / "user.js"
        if not uj.exists():
            continue
        lines = uj.read_text(encoding="utf-8").splitlines(keepends=True)
        kept = [line for line in lines if MARK not in line]
        if len(kept) != len(lines):
            if any(line.strip() for line in kept):
                uj.write_text("".join(kept), encoding="utf-8")
            else:
                uj.unlink()
            removed.append(f"{uj} (NEXUS line)")
    print("Removed:\n  " + "\n  ".join(removed) if removed else "Nothing to remove.")
    if removed:
        print("Restart Zen to turn remote control off.")
    return 0


def status(port: int = 9222) -> dict[str, bool]:
    return {
        "wrapper": wrapper_path().exists() and _is_ours(wrapper_path()),
        "launcher": desktop_path().exists() and _is_ours(desktop_path()),
        "prefs": all("remote.prefs.recommended" in ((p / "user.js").read_text(encoding="utf-8") if (p / "user.js").exists() else "") for p in profile_dirs()),
        "system_zen": shutil.which("zen-browser") is not None,
    }
