"""macOS pieces that can be checked on Linux: command choices, escaping, backend selection."""
from __future__ import annotations

import asyncio

import pytest

from nexus import platform as plat


def test_applescript_strings_cannot_break_out():
    s = plat.applescript_string('hi" & do shell script "rm -rf ~" & "')
    assert s.startswith('"') and s.endswith('"') and '\\"' in s and s.count('"') - s.count('\\"') == 2


def test_mac_commands(monkeypatch):
    monkeypatch.setattr(plat, "IS_MAC", True)
    assert plat.clipboard_read() == ["pbpaste"] and plat.clipboard_write() == ["pbcopy"]
    assert plat.opener() == "/usr/bin/open"
    argv = plat.notify_argv("Timer", 'Tea "done"')
    assert argv[0] == "osascript" and '\\"done\\"' in argv[2]


def test_mac_backend_is_chosen_on_darwin(monkeypatch):
    import sys

    from nexus.desktop.base import make_desktop

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
    for k in ("XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP", "DESKTOP_SESSION", "KDE_FULL_SESSION"):
        monkeypatch.delenv(k, raising=False)
    assert make_desktop().name == "macos"


def test_mac_shortcut_scripts(monkeypatch):
    from nexus.desktop.macos import MacDesktop

    sent = []

    async def fake(self, script, *, js=False, timeout=8.0):
        sent.append(script)
        return ""

    monkeypatch.setattr(MacDesktop, "_osa", fake)
    d = MacDesktop()
    asyncio.run(d.send_shortcut(["super", "shift"], "t"))
    asyncio.run(d.send_shortcut(["ctrl"], "left"))
    asyncio.run(d.type_text('say "hi"'))
    assert sent == ['tell application "System Events" to keystroke "t" using {command down, shift down}',
                    'tell application "System Events" to key code 123 using {control down}',
                    'tell application "System Events" to keystroke "say \\"hi\\""']


def test_mac_app_index(tmp_path, monkeypatch):
    from pathlib import Path

    from nexus.desktop import applications as apps

    monkeypatch.setattr(plat, "IS_MAC", True)
    fake_apps = tmp_path / "Applications"
    (fake_apps / "Safari.app").mkdir(parents=True)
    real_is_dir = Path.is_dir
    monkeypatch.setattr(Path, "glob", lambda self, pat, **kw: (fake_apps / "Safari.app",) if str(self) == "/Applications" and pat == "*.app" else ())
    monkeypatch.setattr(Path, "is_dir", lambda self: True if str(self) == "/Applications" else real_is_dir(self))
    monkeypatch.setattr(apps, "_data_dirs", lambda: [])
    idx = apps.ApplicationIndex()
    idx.refresh()
    app, _ = idx.best("browser")
    assert app is not None and app.name == "Safari" and app.argv()[:2] == ["open", "-a"]
