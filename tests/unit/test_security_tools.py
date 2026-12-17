import asyncio
from pathlib import Path

import pytest

from nexus.security.policy import Assessment, PathGuard, PermissionDenied, PolicyEngine, RiskLevel, Verdict
from nexus.security.secrets import contains_secret
from nexus.core.config import SecurityConfig
from nexus.tools.base import Tool, ToolArgs, ToolContext, ToolResult
from nexus.tools.executor import ToolExecutor
from nexus.tools.registry import ToolRegistry
from nexus.tools.terminal import classify, parse_command
from tests.helpers import call, make_services


# ── policy ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "level, auto, override, expected",
    [
        (0, 1, "", Verdict.ALLOW),
        (1, 1, "", Verdict.ALLOW),
        (2, 1, "", Verdict.ASK),
        (3, 3, "", Verdict.ASK),          # level 3 is never auto-approved
        (3, 1, "allow", Verdict.ASK),     # not even by an override
        (2, 1, "allow", Verdict.ALLOW),
        (0, 1, "ask", Verdict.ASK),
        (0, 1, "deny", Verdict.DENY),
        (1, 0, "", Verdict.ASK),
    ],
)
def test_policy_matrix(level, auto, override, expected):
    cfg = SecurityConfig(auto_approve_level=auto, tool_overrides={"t": override} if override else {})
    assert PolicyEngine(cfg).decide("t", Assessment(RiskLevel(level))).verdict == expected


def test_disabled_tool_denied():
    assert PolicyEngine(SecurityConfig(), ["t"]).decide("t", Assessment(RiskLevel.READ_ONLY)).verdict == Verdict.DENY


def test_path_guard(tmp_path):
    root = tmp_path / "root"
    (root / "a").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "link").symlink_to(outside)
    g = PathGuard([str(root)])
    assert g.resolve(root / "a" / "new.txt") == root / "a" / "new.txt"
    for bad in [root / ".." / "outside", root / "link" / "x", "/etc/passwd", ""]:
        with pytest.raises(PermissionDenied):
            g.resolve(bad)
    assert g.is_sensitive(Path.home() / ".ssh" / "id_ed25519")
    assert g.is_sensitive(Path("/home/u/token.txt"))
    assert not g.is_sensitive(Path("/home/u/notes.md"))


@pytest.mark.parametrize(
    "cmd, level",
    [
        ("ls -la", 0), ("git status", 0), ("git log --oneline", 0), ("df -h", 0), ("pacman -Qi python", 0),
        ("git push", 3), ("rm -rf /", 3), ("sudo pacman -Syu", 3), ("pacman -S vim", 3), ("bash -c ls", 3),
        ("find . -delete", 3), ("curl http://x", 3), ("systemctl restart sshd", 3),
        ("pip install requests", 2), ("make", 2), ("python script.py", 2), ("python", 2), ("touch x", 2),
        ("systemctl --user restart foo", 2),
    ],
)
def test_command_classification(cmd, level):
    assert classify(parse_command(cmd)).level == level


@pytest.mark.parametrize("cmd", ["ls | grep x", "echo hi > f", "a && b", "ls; rm x", "echo $(whoami)"])
def test_shell_operators_rejected(cmd):
    with pytest.raises(PermissionDenied):
        parse_command(cmd)


@pytest.mark.parametrize(
    "text, secret",
    [
        ("my password is hunter2", True), ("api key: sk-abcdefghijklmnop1234", True),
        ("ghp_abcdefghijklmnopqrstuvwxyz0123", True), ("User prefers Zen browser", False),
        ("The project lives in ~/NEXUS", False), ("aB3dE5fG7hJ9kL1mN3pQ5rS7tU9vW1xY3", True),
    ],
)
def test_secret_detection(text, secret):
    assert contains_secret(text) is secret


# ── executor ──────────────────────────────────────────────────────────────


class Echo(Tool):
    name = "echo"
    description = "echo"

    class Args(ToolArgs):
        text: str

    async def run(self, args, ctx):
        return ToolResult.success(args.text)


class Danger(Tool):
    name = "danger"
    description = "danger"
    risk = RiskLevel.SENSITIVE

    async def run(self, args, ctx):
        return ToolResult.success("did it")


class Slow(Tool):
    name = "slow"
    description = "slow"
    timeout = 0.05

    async def run(self, args, ctx):
        await asyncio.sleep(1)
        return ToolResult.success("never")


class Downgrader(Tool):
    name = "downgrader"
    description = "tries to lower its own risk"
    risk = RiskLevel.SENSITIVE

    def assess(self, args, s):
        return Assessment(RiskLevel.READ_ONLY)

    async def run(self, args, ctx):
        return ToolResult.success("ran")


def _executor():
    s = make_services()
    reg = ToolRegistry()
    for t in (Echo(), Danger(), Slow(), Downgrader()):
        reg.register(t)
    return s, ToolExecutor(reg, s)


def test_executor_validation_and_unknown():
    async def go():
        s, ex = _executor()
        ctx = ToolContext(services=s)
        r1 = await ex.execute(call("nope"), ctx)
        r2 = await ex.execute(call("echo", text=1, extra=2), ctx)
        r3 = await ex.execute(call("echo", text="hi"), ctx)
        r4 = await ex.execute(call("slow"), ctx)
        return r1, r2, r3, r4

    r1, r2, r3, r4 = asyncio.run(go())
    assert not r1.ok and "Unknown tool" in r1.summary
    assert not r2.ok and "Invalid arguments" in r2.summary
    assert r3.ok and r3.summary == "hi"
    assert not r4.ok and "timed out" in r4.summary


@pytest.mark.parametrize("answer", [True, False])
def test_approval_flow(answer):
    async def go():
        s, ex = _executor()
        seen = []

        def approve(e):
            seen.append(e.payload)
            s.approvals.resolve(e.payload["id"], answer)

        s.bus.subscribe("tool.approval_required", approve)
        return await ex.execute(call("danger"), ToolContext(services=s)), seen, s

    result, seen, s = asyncio.run(go())
    assert len(seen) == 1 and seen[0]["level"] == 2
    assert result.ok is answer
    assert any(e.get("event") == "approval" and e.get("approved") is answer for e in s.audit.tail())


def test_approval_timeout_denies():
    async def go():
        s, ex = _executor()
        s.approvals.timeout = 0.05
        return await ex.execute(call("danger"), ToolContext(services=s))

    assert not asyncio.run(go()).ok


def test_tool_cannot_lower_its_risk_and_background_cannot_approve():
    async def go():
        s, ex = _executor()
        asked = []
        s.bus.subscribe("tool.approval_required", lambda e: (asked.append(1), s.approvals.resolve(e.payload["id"], False)))
        r1 = await ex.execute(call("downgrader"), ToolContext(services=s))
        r2 = await ex.execute(call("danger"), ToolContext(services=s, interactive=False))
        r3 = await ex.execute(call("danger"), ToolContext(services=s, interactive=False, preapproved=frozenset({"danger"})))
        return r1, r2, r3, asked

    r1, r2, r3, asked = asyncio.run(go())
    assert not r1.ok and asked == [1]
    assert not r2.ok and "approval" in r2.summary
    assert r3.ok


# ── real tools against a temp tree ────────────────────────────────────────


def test_filesystem_tools(tmp_path):
    from nexus.tools import filesystem as fs

    async def go():
        s = make_services(security__allowed_roots=[str(tmp_path)])
        s.policy.guard = PathGuard([str(tmp_path)])
        reg = ToolRegistry()
        reg.register_module(fs)
        ex = ToolExecutor(reg, s)
        s.bus.subscribe("tool.approval_required", lambda e: s.approvals.resolve(e.payload["id"], True))
        ctx = ToolContext(services=s)
        out = {}
        out["create"] = await ex.execute(call("create_file", path=str(tmp_path / "a.txt"), content="hello\nworld\n"), ctx)
        out["again"] = await ex.execute(call("create_file", path=str(tmp_path / "a.txt"), content="x"), ctx)
        out["read"] = await ex.execute(call("read_file", path=str(tmp_path / "a.txt")), ctx)
        out["edit"] = await ex.execute(call("edit_file", path=str(tmp_path / "a.txt"), old_text="world", new_text="nexus"), ctx)
        out["search"] = await ex.execute(call("search_files", pattern="*.txt", root=str(tmp_path)), ctx)
        out["list"] = await ex.execute(call("list_directory", path=str(tmp_path)), ctx)
        out["escape"] = await ex.execute(call("read_file", path=str(tmp_path / ".." / "x")), ctx)
        out["secret"] = await ex.execute(call("create_file", path=str(tmp_path / ".env"), content="K=V"), ctx)
        return out

    out = asyncio.run(go())
    assert out["create"].ok and not out["again"].ok
    assert "world" in out["read"].data
    assert out["edit"].ok and (tmp_path / "a.txt").read_text() == "hello\nnexus\n"
    assert out["search"].ok and out["search"].data[0]["name"] == "a.txt"
    assert out["list"].ok
    assert not out["escape"].ok and "outside" in out["escape"].summary
    assert not out["secret"].ok


def test_run_command_tool(tmp_path):
    from nexus.tools import terminal

    async def go():
        s = make_services(security__allowed_roots=[str(tmp_path)])
        reg = ToolRegistry()
        reg.register_module(terminal)
        ex = ToolExecutor(reg, s)
        ctx = ToolContext(services=s)
        ok = await ex.execute(call("run_command", command="echo hello", cwd=str(tmp_path)), ctx)
        piped = await ex.execute(call("run_command", command="ls | wc", cwd=str(tmp_path)), ctx)
        missing = await ex.execute(call("run_command", command="definitely-not-a-program", cwd=str(tmp_path)), ctx)
        return ok, piped, missing

    ok, piped, missing = asyncio.run(go())
    assert ok.ok and ok.data["stdout"].strip() == "hello"
    assert not piped.ok and "shell operators" in piped.summary
    assert not missing.ok


def test_application_index(tmp_path):
    from nexus.desktop.applications import ApplicationIndex

    apps = tmp_path / "applications"
    apps.mkdir()
    (apps / "org.mozilla.firefox.desktop").write_text("[Desktop Entry]\nType=Application\nName=Firefox\nExec=firefox %u\n")
    (apps / "kitty.desktop").write_text("[Desktop Entry]\nType=Application\nName=kitty\nGenericName=Terminal emulator\nExec=kitty\n")
    (apps / "hidden.desktop").write_text("[Desktop Entry]\nType=Application\nName=Hidden\nExec=x\nNoDisplay=true\n")
    idx = ApplicationIndex([tmp_path])
    assert idx.refresh() == 2
    assert idx.find("firefox")[0].argv() == ["firefox"]
    assert idx.find("terminal")[0].name == "kitty"
    assert idx.find("firefx")[0].name == "Firefox"
    assert idx.find("hidden") == []


def test_ssrf_guard():
    from nexus.tools.web import _public_host

    assert not _public_host("localhost")
    assert not _public_host("127.0.0.1")
    assert not _public_host("192.168.1.1")


def test_hyprland_adapter_with_fake_socket(tmp_path):
    from nexus.desktop.hyprland import Hyprland, HyprlandError
    import json

    received = []

    async def go():
        async def handle(reader, writer):
            cmd = (await reader.read(4096)).decode()
            received.append(cmd)
            if cmd == "j/clients":
                writer.write(json.dumps([{"address": "0xabc", "title": "Docs", "class": "firefox", "workspace": {"id": 1, "name": "1"}, "focusHistoryID": 0, "mapped": True}]).encode())
            elif cmd.startswith("dispatch"):
                writer.write(b"ok")
            await writer.drain()
            writer.close()

        server = await asyncio.start_unix_server(handle, path=str(tmp_path / ".socket.sock"))
        h = Hyprland(tmp_path)
        wins = await h.windows()
        await h.focus("0xabc")
        with pytest.raises(HyprlandError):
            await h.focus("0xabc,class:evil")
        with pytest.raises(HyprlandError):
            await h.switch_workspace("1; exec rm")
        server.close()
        return wins

    wins = asyncio.run(go())
    assert wins[0].title == "Docs" and wins[0].app_class == "firefox"
    assert received == ["j/clients", "dispatch focuswindow address:0xabc"]


def test_hyprland_adapter_switches_to_lua_dialect(tmp_path):
    """Hyprland 0.55+ wraps dispatch args in Lua; the adapter must detect and adapt."""
    from nexus.desktop.hyprland import Hyprland, HyprlandError

    received = []

    async def go():
        async def handle(reader, writer):
            cmd = (await reader.read(4096)).decode()
            received.append(cmd)
            arg = cmd.removeprefix("dispatch ")
            if arg.startswith("hl."):
                reply = "error: nil field" if "bogus" in arg else "ok"
            else:
                reply = f'error: [string "return hl.dispatch({arg})"]:1: \')\' expected'
            writer.write(reply.encode())
            await writer.drain()
            writer.close()

        server = await asyncio.start_unix_server(handle, path=str(tmp_path / ".socket.sock"))
        h = Hyprland(tmp_path)
        await h.set_floating("0xabc", True)
        await h.move_resize("0xabc", 10, 20, 300, 400)
        await h.exec('notify-send "hi"\nrm')
        with pytest.raises(HyprlandError):
            await h.act(("x", ""), "hl.dsp.bogus()")
        server.close()

    asyncio.run(go())
    assert received[0] == "dispatch setfloating address:0xabc"
    assert received[1] == 'dispatch hl.dsp.window.float({ action = "enable", window = "address:0xabc" })'
    assert received[2] == 'dispatch hl.dsp.window.resize({ x = 300, y = 400, window = "address:0xabc" })'
    assert received[3] == 'dispatch hl.dsp.window.move({ x = 10, y = 20, window = "address:0xabc" })'
    assert received[4] == 'dispatch hl.dsp.exec_cmd("notify-send \\"hi\\"\\nrm")'


def test_ssrf_hook_checks_every_redirect_hop(monkeypatch):
    """A public URL that redirects to localhost must be refused before the hop is fetched."""
    import httpx
    from nexus.tools import web

    monkeypatch.setattr(web, "_public_host", lambda host: host == "public.example")
    fetched = []

    def handler(request: httpx.Request) -> httpx.Response:
        fetched.append(str(request.url))
        if request.url.host == "public.example":
            return httpx.Response(302, headers={"location": "http://127.0.0.1:11434/api/tags"})
        return httpx.Response(200, text="internal data")

    async def go():
        async with web.safe_client(transport=httpx.MockTransport(handler), follow_redirects=True) as client:
            with pytest.raises(web.PrivateAddressRefused):
                await client.get("http://public.example/x")

    asyncio.run(go())
    assert fetched == ["http://public.example/x"]  # the internal hop was never requested


def test_sensitive_window_capture_needs_separate_consent(tmp_path):
    from nexus.tools.vision_tools import SensitiveCaptureRefused, guarded_capture
    from nexus.tools.base import ToolContext
    from tests.helpers import make_services

    captured = []

    class FakePerception:
        async def focused_title(self):
            return "Bitwarden — Vault"

        def looks_sensitive(self, title):
            return "bitwarden" in title.lower()

        async def capture(self, target):
            captured.append(target)

    s = make_services(provider=None)
    s.perception = FakePerception()

    async def go():
        ctx = ToolContext(s, asyncio.Event(), "t", None, interactive=False)
        with pytest.raises(SensitiveCaptureRefused):
            await guarded_capture(ctx, "screen")
        ctx = ToolContext(s, asyncio.Event(), "t", None, interactive=True)
        task = asyncio.create_task(guarded_capture(ctx, "screen"))
        await asyncio.sleep(0.05)
        s.approvals.resolve_latest(False)
        with pytest.raises(SensitiveCaptureRefused):
            await task

    asyncio.run(go())
    assert captured == []
