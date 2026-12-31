"""Find a control on screen by its visible text ("where's the Export button?").

The screen is OCR'd (the screenshot is deleted straight away) and the best-matching text is returned
with its box in screen coordinates, so the panel can draw a ring around it (Hyprland) or the pointer
can be moved there (KDE, where a widget can't draw over other apps).
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher


def _norm(t: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", t.casefold()).split())


def best_match(lines: list[dict], target: str) -> dict | None:
    """The OCR line that best matches `target` (exact word match first, then fuzzy), or None."""
    want = _norm(target)
    if not want:
        return None
    best, score = None, 0.0
    for line in lines:
        text = _norm(line.get("text", ""))
        if not text:
            continue
        if re.search(rf"(?<![a-z0-9]){re.escape(want)}(?![a-z0-9])", text):
            s = 1.0 + (len(want) / max(len(text), 1))  # prefer lines that are mostly the target
        else:
            s = SequenceMatcher(None, want, text).ratio()
            if len(text) > len(want) * 3:
                s *= 0.6
        if s > score:
            best, score = line, s
    return best if score >= 0.72 else None
