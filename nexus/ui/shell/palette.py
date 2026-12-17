#!/usr/bin/env python3
"""Adaptive colours for the NEXUS shell.

Usage: palette.py [wallpaper-path]   -> prints one JSON object on stdout.

Finds the current wallpaper (argument, else `awww query`, else `swww query`),
looks at the strip behind the top bar, and picks accents from the wallpaper whose
hue sits far from that backdrop, plus a "dark"/"light" mode, so the capsule and
panels stand out instead of blending in. Needs Pillow; without it (or without a
wallpaper) it prints the fallback palette and the shell keeps its normal colours.
Results are cached by path + mtime in $XDG_CACHE_HOME/nexus/palette.json.
Runs locally; nothing leaves the machine.
"""
from __future__ import annotations

import colorsys
import json
import os
import re
import subprocess
import sys

FALLBACK = {"ok": False, "accent": "", "accent2": "", "accent3": "",
            "backdrop": "#000000", "luma": 0.0, "mode": "dark", "path": ""}


def _hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, round(v * 255))) for v in rgb)


def _hue_gap(a: float, b: float) -> float:
    d = abs(a - b) % 1.0
    return min(d, 1 - d)


def _vivid(h: float, s: float, light: float) -> str:
    return _hex(colorsys.hls_to_rgb(h % 1.0, light, max(0.6, min(0.92, s * 1.4))))


def current_wallpaper() -> str:
    for cmd in (["awww", "query"], ["swww", "query"]):
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=3).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        m = re.search(r"image:\s*(.+)$", out, re.M)
        if m:
            return m.group(1).strip()
    return ""


def analyse(path: str) -> dict:
    from PIL import Image

    im = Image.open(path).convert("RGB")
    im.thumbnail((320, 320))
    w, h = im.size
    strip = im.crop((int(w * 0.25), 0, int(w * 0.75), max(1, int(h * 0.14))))
    pixels = list(strip.get_flattened_data() if hasattr(strip, "get_flattened_data") else strip.getdata())
    r, g, b = (sum(c) / len(pixels) / 255 for c in zip(*pixels))
    luma = 0.2126 * r + 0.7152 * g + 0.0722 * b
    bh, _bl, bs = colorsys.rgb_to_hls(r, g, b)

    q = im.quantize(12, method=Image.Quantize.MEDIANCUT)
    pal = q.getpalette()
    total = w * h
    cands = []
    for count, idx in q.getcolors():
        ch, cl, cs = colorsys.rgb_to_hls(*(v / 255 for v in pal[idx * 3: idx * 3 + 3]))
        if cs < 0.08 or cl < 0.07 or cl > 0.95:
            continue
        gap = _hue_gap(ch, bh) if bs > 0.06 else 0.5
        cands.append(((count / total) ** 0.5 * cs * (0.3 + 2.0 * gap), ch, cs))
    cands.sort(reverse=True)

    if cands:
        _, h1, s1 = cands[0]
    else:  # grey wallpaper: complementary to the backdrop, or classic blue
        h1, s1 = ((bh + 0.5) % 1.0, 0.7) if bs > 0.06 else (0.59, 0.8)
    if bs > 0.06 and _hue_gap(h1, bh) < 0.12:  # keep the accent away from the backdrop hue
        step = 0.12 - _hue_gap(h1, bh)
        h1 = h1 + step if ((h1 - bh) % 1.0) < 0.5 else h1 - step
    second = next(((ch, cs) for _, ch, cs in cands[1:] if _hue_gap(ch, h1) > 0.06), None)
    h2, s2 = second if second else (h1 + 0.09, s1)
    third = next(((ch, cs) for _, ch, cs in cands[1:]
                  if _hue_gap(ch, h1) > 0.06 and _hue_gap(ch, h2) > 0.06), None)
    h3, s3 = third if third else (h1 - 0.11, s1)

    return {"ok": True, "accent": _vivid(h1, s1, 0.62), "accent2": _vivid(h2, s2, 0.66),
            "accent3": _vivid(h3, s3, 0.70), "backdrop": _hex((r, g, b)), "luma": round(luma, 3),
            "mode": "light" if luma > 0.5 else "dark", "path": path}


def palette(path: str = "") -> dict:
    path = path or current_wallpaper()
    if not path or not os.path.isfile(path):
        return dict(FALLBACK)
    cache_dir = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "nexus")
    cache = os.path.join(cache_dir, "palette.json")
    key = f"{path}|{int(os.path.getmtime(path))}"
    try:
        with open(cache, encoding="utf-8") as f:
            data = json.load(f)
        if data.get("key") == key:
            return data["value"]
    except (OSError, ValueError, KeyError):
        pass
    try:
        value = analyse(path)
    except Exception as e:  # missing Pillow, unreadable image ...
        return dict(FALLBACK, error=type(e).__name__)
    try:
        os.makedirs(cache_dir, exist_ok=True)
        with open(cache, "w", encoding="utf-8") as f:
            json.dump({"key": key, "value": value}, f)
    except OSError:
        pass
    return value


if __name__ == "__main__":
    print(json.dumps(palette(sys.argv[1] if len(sys.argv) > 1 else "")))
