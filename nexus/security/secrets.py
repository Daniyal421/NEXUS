"""Heuristics that keep secrets out of memory and notifications."""

from __future__ import annotations

import math
import re

_PATTERNS = [
    re.compile(r"(?i)\b(password|passwd|passphrase|pin code|api[_ -]?key|secret|token|private key)\b\s*(is|=|:)\s*\S+"),
    re.compile(r"(?i)\bmy (password|pin|passphrase)\b"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\b\d{4}[ -]?\d{4}[ -]?\d{4}[ -]?\d{4}\b"),  # card-like numbers
]


def _high_entropy_token(text: str) -> bool:
    for token in re.findall(r"[A-Za-z0-9+/_\-=]{28,}", text):
        counts = {c: token.count(c) for c in set(token)}
        entropy = -sum(n / len(token) * math.log2(n / len(token)) for n in counts.values())
        if entropy > 4.0 and any(c.isdigit() for c in token) and any(c.isalpha() for c in token):
            return True
    return False


def contains_secret(text: str) -> bool:
    return any(p.search(text) for p in _PATTERNS) or _high_entropy_token(text)
