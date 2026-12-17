"""Computer-control safety rules: typing/Enter into terminals, email drafts,
tool selection for browser tasks, and the reversible browser setup."""

from __future__ import annotations

import asyncio
from urllib.parse import parse_qs, urlparse

import pytest

from nexus.core.tool_selector import ToolSelector
from nexus.desktop.hyprland import Window
from nexus.security.policy import Assessment, PermissionDenied, RiskLevel
from nexus.tools.base import Tool, ToolArgs, ToolContext, ToolResult
from nexus.tools.builtin import build_registry
from nexus.tools.executor import ToolExecutor
from nexus.tools.registry import ToolRegistry
from tests.helpers import call, make_services


class FakeHypr:
    available = True

    def __init__(self, app_class: str) -> None:
        self.win = Window("0x1", "win", app_class, "1", 1, 1, False, False, 0, (0, 0), (100, 100))

    async def active_window(self):
        return self.win

    async def windows(self):
        return [self.win]


async def _level(tool_name: str, focused: str, **arguments) -> Assessment:
    s = make_services()
    s.hyprland = FakeHypr(focused)
    tool = build_registry().get(tool_name)
    args = tool.Args.model_validate(arguments)
    static = tool.assess(args, s)
    if static.level < tool.risk:
        static = Assessment(tool.risk, static.reason)
    refined = await tool.refine(args, s, static)
    return refined if refined.level >= static.level else static


@pytest.mark.parametrize("tool,focused,args,level", [
    ("type_text", "firefox", {"text": "hello"}, RiskLevel.REVERSIBLE),
    ("type_text", "kitty", {"text": "ls -la"}, RiskLevel.SENSITIVE),
    ("type_text", "kitty", {"text": "rm -rf ~\n"}, RiskLevel.DESTRUCTIVE),  # Enter in a terminal runs it
    ("type_text", "discord", {"text": "hi\n"}, RiskLevel.SENSITIVE),
    ("send_shortcut", "kitty", {"key": "Return"}, RiskLevel.DESTRUCTIVE),
    ("send_shortcut", "thunar", {"key": "Return"}, RiskLevel.SENSITIVE),
    ("send_shortcut", "zen", {"mods": ["CTRL"], "key": "T"}, RiskLevel.REVERSIBLE),
    ("send_shortcut", "zen", {"mods": ["SUPER"], "key": "Q"}, RiskLevel.SENSITIVE),
])
def test_keyboard_risk_depends_on_the_focused_window(tool, focused, args, level):
    assert asyncio.run(_level(tool, focused, **args)).level == level


def test_enter_stays_guarded_when_the_live_check_fails():
    """If the focused window can't be read, typing a newline still asks."""
    s = make_services()
    s.hyprland = None
    tool = build_registry().get("type_text")
    args = tool.Args.model_validate({"text": "make install\n"})
    assert tool.assess(args, s).level >= RiskLevel.SENSITIVE


class _Refiner(Tool):
    name = "refiner"
    description = "test"
    risk = RiskLevel.REVERSIBLE
    mode = "raise"

    async def refine(self, args, s, assessment):
        if self.mode == "raise":
            return Assessment(RiskLevel.DESTRUCTIVE, "live check found something risky")
        if self.mode == "lower":
            return Assessment(RiskLevel.READ_ONLY, "trust me")
        if self.mode == "deny":
            raise PermissionDenied("not allowed")
        raise RuntimeError("live state unavailable")

    async def run(self, args, ctx):
        return ToolResult.success("ran")


@pytest.mark.parametrize("mode,asked_level,ok", [("raise", 3, False), ("lower", None, True), ("deny", None, False), ("error", None, True)])
def test_executor_applies_refine_but_never_lowers(mode, asked_level, ok):
    async def go():
        s = make_services()
        reg = ToolRegistry()
        tool = _Refiner()
        tool.mode = mode
        reg.register(tool)
        asked = []
        s.bus.subscribe("tool.approval_required", lambda e: (asked.append(e.payload["level"]), s.approvals.resolve(e.payload["id"], False)))
        result = await ToolExecutor(reg, s).execute(call("refiner"), ToolContext(services=s))
        return result, asked

    result, asked = asyncio.run(go())
    assert result.ok is ok
    assert asked == ([asked_level] if asked_level else [])


def test_draft_email_urls_and_validation():
    reg = build_registry()
    tool = reg.get("draft_email")
    s = make_services()
    args = tool.Args.model_validate({"to": "sam@example.com", "subject": "Friday", "body": "Hi Sam,\n\nSee you Friday.\n\nAlex"})
    url = urlparse(tool._url(args, "gmail"))
    q = parse_qs(url.query)
    assert url.netloc == "mail.google.com" and q["view"] == ["cm"]
    assert q["to"] == ["sam@example.com"] and q["su"] == ["Friday"] and q["body"][0].startswith("Hi Sam,\n\n")
    assert "outlook.live.com" in tool._url(args, "outlook")
    assert tool._url(args, "mailto").startswith("mailto:sam@example.com?")
    assert tool.assess(args, s).level == RiskLevel.REVERSIBLE  # a draft sends nothing
    bad = tool.Args.model_validate({"to": "Sam from work", "subject": "x", "body": "y"})
    with pytest.raises(PermissionDenied):
        tool.assess(bad, s)


def test_send_email_is_always_level_three():
    tool = build_registry().get("send_email")
    assert tool.risk == RiskLevel.DESTRUCTIVE


def test_selector_offers_browser_tools_for_web_tasks():
    reg = build_registry()
    s = make_services()
    s.browser = type("B", (), {"installed": lambda self: True})()
    available = reg.available(s)
    names = {t.name for t in ToolSelector().select("draft an email to Sam about Friday and then open youtube", available)}
    assert {"draft_email", "open_url", "browser_read_page"} <= names
    names = {t.name for t in ToolSelector().select("play some lofi music on youtube", available)}
    assert "play_youtube" in names
    names = {t.name for t in ToolSelector().select("summarise this page", available)}
    assert "browser_read_page" in names


def test_browser_setup_is_reversible(tmp_path, monkeypatch):
    from nexus.app import browser_setup as bs

    home = tmp_path / "home"
    (home / ".config/zen/abc.Default").mkdir(parents=True)
    (home / ".config/zen/profiles.ini").write_text("[Profile0]\nName=Default\nIsRelative=1\nPath=abc.Default\nDefault=1\n")
    (home / ".config/zen/abc.Default/user.js").write_text('user_pref("my.own.pref", 1);\n')
    system_desktop = tmp_path / "zen.desktop"
    system_desktop.write_text("[Desktop Entry]\nName=Zen\nExec=/opt/zen-browser-bin/zen-bin %u\n")
    fake_exe = tmp_path / "bin/zen-browser"
    fake_exe.parent.mkdir()
    fake_exe.write_text("#!/bin/sh\n")
    fake_exe.chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_DATA_HOME", str(home / ".local/share"))
    monkeypatch.setenv("PATH", f"{home / '.local/bin'}:{fake_exe.parent}")
    monkeypatch.setattr(bs, "SYSTEM_DESKTOP", system_desktop)

    assert bs.setup(9333, assume_yes=True) == 0
    wrapper = (home / ".local/bin/zen-browser").read_text()
    assert f"exec {fake_exe} --remote-debugging-port 9333" in wrapper
    desktop = (home / ".local/share/applications/zen.desktop").read_text()
    assert f"Exec={home}/.local/bin/zen-browser %u" in desktop
    userjs = (home / ".config/zen/abc.Default/user.js").read_text()
    assert "my.own.pref" in userjs and 'user_pref("remote.prefs.recommended", false)' in userjs
    assert bs.setup(9333, assume_yes=True) == 0  # idempotent
    assert userjs == (home / ".config/zen/abc.Default/user.js").read_text()
    assert bs._system_executable() == str(fake_exe)  # never wraps itself

    assert bs.undo() == 0
    assert not (home / ".local/bin/zen-browser").exists()
    assert not (home / ".local/share/applications/zen.desktop").exists()
    assert (home / ".config/zen/abc.Default/user.js").read_text() == 'user_pref("my.own.pref", 1);\n'


def test_setup_never_overwrites_files_it_did_not_create(tmp_path, monkeypatch):
    from nexus.app import browser_setup as bs

    home = tmp_path / "home"
    mine = home / ".local/bin/zen-browser"
    mine.parent.mkdir(parents=True)
    mine.write_text("#!/bin/sh\n# my own wrapper\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_DATA_HOME", str(home / ".local/share"))
    monkeypatch.setattr(bs, "SYSTEM_DESKTOP", tmp_path / "missing.desktop")
    monkeypatch.setattr(bs, "_system_executable", lambda: "/usr/bin/zen-browser")
    bs.setup(9222, assume_yes=True)
    bs.undo()
    assert mine.read_text() == "#!/bin/sh\n# my own wrapper\n"


def test_zen_profile_is_a_sensitive_path(tmp_path):
    from nexus.security.policy import PathGuard

    assert PathGuard.is_sensitive(__import__("pathlib").Path("/home/u/.config/zen/abc.Default/cookies.sqlite"))
