"""Ask about an area: slurp's selection goes to grim; cancelling is a clear error."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from nexus.desktop import hyprland as H
from nexus.core.fast_intents import parse


def test_area_capture_uses_the_selected_region(tmp_path, monkeypatch):
    calls = []

    async def run(argv, timeout=None, **kw):
        calls.append(argv)
        if argv[0] == "slurp":
            return SimpleNamespace(ok=True, stdout="10,20 300x200\n", stderr="")
        return SimpleNamespace(ok=True, stdout="", stderr="")

    monkeypatch.setattr(H.process, "run", run)
    monkeypatch.setattr(H.shutil, "which", lambda name: "/usr/bin/" + name)
    h = H.Hyprland(tmp_path)
    monkeypatch.setattr(H.Hyprland, "available", property(lambda self: False))
    asyncio.run(h.capture(tmp_path / "x.png", "area"))
    assert calls[-1] == ["grim", "-g", "10,20 300x200", str(tmp_path / "x.png")]


def test_cancelled_selection(tmp_path, monkeypatch):
    async def run(argv, timeout=None, **kw):
        return SimpleNamespace(ok=False, stdout="", stderr="selection cancelled")

    monkeypatch.setattr(H.process, "run", run)
    monkeypatch.setattr(H.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(H.Hyprland, "available", property(lambda self: False))
    with pytest.raises(H.HyprlandError, match="cancelled"):
        asyncio.run(H.Hyprland(tmp_path).capture(tmp_path / "x.png", "area"))


def test_area_phrases():
    assert parse("what's this bit?").args["target"] == "area"
    assert parse("explain this part of my screen").args["target"] == "area"
    assert parse("what does this error mean").args["target"] == "active_window"
