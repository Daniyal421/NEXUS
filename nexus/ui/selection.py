""""Explain this": turn the text you highlighted into a request (SUPER+X → `nexus explain`)."""

from __future__ import annotations

import asyncio
import re
import shutil

MAX_CHARS = 6000

_ERROR = re.compile(
    r"(Traceback \(most recent call last\)|\b\w*(?:Error|Exception)\b[:(]|\berror(?:\[\w+\])?:|\bfatal:|\bpanicked at\b|"
    r"\bsegmentation fault\b|\bundefined reference\b|\bcommand not found\b|\bNo such file or directory\b|\bPermission denied\b|"
    r"^\s*at [\w.$<>]+\(.*:\d+\)|\bexit (?:code|status) [1-9])", re.I | re.M)
_CODE = re.compile(
    r"(^\s*(?:def|class|import|from|fn|func|function|const|let|var|pub|impl|struct|enum|#include|package|public|private|return|if|for|while)\b|"
    r"[{};]\s*$|=>|::|\)\s*\{|^\s*[\w.]+\s*=\s*[^=]|^\s*(?:\$|#)\s*\w+ -)", re.M)


def kind_of(text: str) -> str:
    """error | code | text"""
    if _ERROR.search(text):
        return "error"
    lines = [x for x in text.splitlines() if x.strip()]
    hits = sum(1 for x in lines if _CODE.search(x))
    if lines and (hits >= 2 or hits / len(lines) >= 0.4):
        return "code"
    return "text"


ASKS = {
    "error": "Explain this error in plain words: what went wrong and how to fix it. Be concrete.",
    "code": "Explain briefly what this code does, and point out any bug or problem you see.",
    "word": "Explain or define this, briefly.",
    "text": "Explain this in plain words and summarise the key point.",
}


def is_selection_request(text: str) -> bool:
    """Everything needed is in the text itself: answer directly, no tools."""
    return any(text.startswith(a) for a in ASKS.values())


def build_request(text: str) -> str:
    text = text.strip()
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS] + "\n…(cut off)"
    kind = kind_of(text)
    ask = ASKS["word" if kind == "text" and len(text.split()) <= 4 else kind]
    fence = "```" if kind != "text" else '"""'
    return f"{ask}\n\n{fence}\n{text}\n{fence}"


async def read_selection() -> str:
    """The highlighted text (primary selection); falls back to the clipboard."""
    from nexus.platform import IS_MAC, clipboard_read

    if IS_MAC:  # macOS has no primary selection: the app copies the selection (⌘C) before asking
        argv = clipboard_read()
        try:
            proc = await asyncio.create_subprocess_exec(*argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            out, _ = await asyncio.wait_for(proc.communicate(), 3)
            return out.decode(errors="replace").strip()
        except (OSError, TimeoutError):
            return ""
    if not shutil.which("wl-paste"):
        return ""
    for args in (["--primary", "--no-newline"], ["--no-newline"]):
        try:
            proc = await asyncio.create_subprocess_exec(
                "wl-paste", *args, "--type", "text/plain",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            out, _ = await asyncio.wait_for(proc.communicate(), 3)
        except (OSError, TimeoutError):
            continue
        text = out.decode(errors="replace").strip()
        if text:
            return text
    return ""
