"""The few OS commands that differ between Linux and macOS, in one place.

Everything else (models, memory, agents, voice I/O through sounddevice) is the same code on both.
"""
from __future__ import annotations

import shutil
import sys

IS_MAC = sys.platform == "darwin"


def clipboard_read() -> list[str] | None:
    """argv that prints the clipboard's text, or None when there's no clipboard tool."""
    if IS_MAC:
        return ["pbpaste"]
    if shutil.which("wl-paste"):
        return ["wl-paste", "--no-newline", "--type", "text"]
    return None


def clipboard_write() -> list[str] | None:
    """argv that reads text on stdin and puts it on the clipboard."""
    if IS_MAC:
        return ["pbcopy"]
    if shutil.which("wl-copy"):
        return ["wl-copy"]
    return None


def opener() -> str | None:
    """The command that opens a file or URL with its default app."""
    if IS_MAC:
        return "/usr/bin/open"
    return shutil.which("xdg-open")


def applescript_string(text: str) -> str:
    """A safe AppleScript string literal (no way to break out of the quotes)."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", " ") + '"'


def notify_argv(title: str, body: str, urgency: str = "normal") -> list[str] | None:
    if IS_MAC:
        script = f"display notification {applescript_string(body[:400])} with title \"NEXUS\" subtitle {applescript_string(title[:120])}"
        return ["osascript", "-e", script]
    if shutil.which("notify-send"):
        return ["notify-send", "--app-name=NEXUS", f"--urgency={urgency}", "--", title, body]
    return None
