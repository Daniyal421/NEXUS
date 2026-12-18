"""The Quickshell front end's backend side: socket protocol, labels, catalog."""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
from pathlib import Path

import pytest

from nexus.core.config import ConfigError, _validate as validate, load_config
from nexus.core.events import Event, EventType
from nexus.core.orchestrator import Orchestrator
from nexus.security.approval import ApprovalRequest
from nexus.tools.builtin import build_registry
from nexus.ui import commands_catalog
from nexus.ui.shell_server import SHELL_DIR, STEP_LABELS, ShellServer, socket_path, step_label
from tests.helpers import FakeProvider, make_services


@pytest.fixture
def short_runtime_dir(monkeypatch):
    # AF_UNIX paths are limited to ~108 bytes; pytest's tmp_path can be longer.
    d = tempfile.mkdtemp(prefix="nx", dir="/tmp")
    monkeypatch.setenv("XDG_RUNTIME_DIR", d)
    yield Path(d)
    shutil.rmtree(d, ignore_errors=True)


class FakeRuntime:
    def __init__(self, script=None):
        self.services = make_services(FakeProvider(script or ["Hello there."]), memory__auto_create=False)
        self.orchestrator = Orchestrator(self.services, build_registry([]))
        self.voice = None
        self.voice_requests: list[bool] = []

    async def start_voice(self) -> bool:
        self.voice_requests.append(True)
        return False

    async def stop_voice(self) -> None:
        self.voice_requests.append(False)


async def _client():
    reader, writer = await asyncio.open_unix_connection(str(socket_path()))

    async def read(kind: str | None = None, timeout: float = 5.0) -> dict:
        while True:
            msg = json.loads(await asyncio.wait_for(reader.readline(), timeout))
            if kind is None or msg["t"] == kind:
                return msg

    def send(obj: dict) -> None:
        writer.write(json.dumps(obj).encode() + b"\n")

    return read, send, writer


def test_hello_events_submit_and_approval(short_runtime_dir):
    async def go():
        rt = FakeRuntime()
        s = rt.services
        await s.memory.start()
        s.bus.bind_loop(asyncio.get_running_loop())
        server = ShellServer(rt)
        await server.start()
        assert oct(socket_path().stat().st_mode & 0o777) == "0o600"
        read, send, writer = await _client()

        hello = await read("hello")
        assert hello["state"] == "idle" and hello["voice"] == "off" and hello["approval"] is None
        assert hello["position"] == "top-right" and hello["wakeWord"]

        # typing in the sidebar runs a normal request; the shell sees it stream
        send({"cmd": "submit", "text": "hi"})
        assert (await read("user"))["text"] == "hi"
        reply = await read("reply")
        assert reply["text"].strip() == "Hello there." and reply["ok"]

        # approvals are shown and answered through the broker, never auto-approved
        req = ApprovalRequest(tool="delete_path", summary="trash x", level=3, reason="deletes x", arguments={"path": "x"})
        pending = asyncio.create_task(s.approvals.request(req))
        shown = await read("approval")
        assert shown["id"] == req.id and shown["level"] == 3
        send({"cmd": "approve", "id": req.id, "approved": False})
        assert await asyncio.wait_for(pending, 5) is False
        assert (await read("approval_done"))["approved"] is False

        # a reconnecting shell is told about a request still waiting for an answer
        req2 = ApprovalRequest(tool="x", summary="x", level=2, reason="r", arguments={})
        pending2 = asyncio.create_task(s.approvals.request(req2))
        await read("approval")
        read2, send2, writer2 = await _client()
        assert (await read2("hello"))["approval"]["id"] == req2.id
        send2({"cmd": "approve", "id": req2.id, "approved": True})
        assert await asyncio.wait_for(pending2, 5) is True

        # voice toggle goes through the runtime
        send({"cmd": "voice", "enabled": True})
        toast = await read("toast")
        assert "Voice could not start" in toast["text"] and rt.voice_requests == [True]

        # "Edit config file" creates the file from the defaults the first time (0600)
        import nexus.ui.shell_server as ss
        opened = []
        real_popen = ss.subprocess.Popen
        ss.subprocess.Popen = lambda argv, **kw: opened.append(argv)
        try:
            send({"cmd": "config"})
            assert "Opened" in (await read("toast"))["text"]
        finally:
            ss.subprocess.Popen = real_popen
        cfg_file = s.config.paths.config_file
        assert cfg_file.exists() and oct(cfg_file.stat().st_mode & 0o777) == "0o600"
        assert opened and opened[0][-1] == str(cfg_file)

        # unknown commands are rejected, not executed
        send({"cmd": "rm -rf /"})
        assert "unknown command" in (await read("toast"))["text"]

        # control socket commands (nexus --toggle) reach the shell
        await s.bus.publish(Event("control.command", {"command": "toggle"}))
        assert (await read("control"))["command"] == "toggle"

        for w in (writer, writer2):
            w.close()
        await server.stop()
        assert not socket_path().exists()

    asyncio.run(go())


def test_tool_events_get_plain_language_labels(short_runtime_dir):
    rt = FakeRuntime()
    server = ShellServer(rt)
    started = server._translate(EventType.TOOL_STARTED, {"tool": "open_url", "summary": "open_url(target='youtube.com', new_tab=True)"})
    assert started == {"t": "tool", "phase": "started", "tool": "open_url", "summary": "Opening youtube.com"}
    failed = server._translate(EventType.TOOL_FAILED, {"tool": "get_datetime", "summary": "get_datetime()", "result": "boom"})
    assert failed["summary"] == "Checking the time — boom"
    # tools with their own describe() keep it
    assert step_label("draft_email", "Draft email to a@b.c") == "Draft email to a@b.c"
    assert step_label("browser_scroll", "browser_scroll(direction='down')") == "Scrolling down"
    assert step_label("set_volume", "set_volume()") == "Volume"
    assert step_label("brand_new_tool", "brand_new_tool()") == "Brand new tool"
    long = step_label("open_url", "open_url(target='" + "a" * 200 + "')")
    assert len(long) < 70 and long.endswith("…")


def test_labels_and_catalog_only_name_real_tools():
    names = {t.name for t in build_registry([]).all()}
    assert set(STEP_LABELS) <= names
    used = {tool for g in commands_catalog.CATALOG for _s, _d, tools, _a in g["items"] for tool in tools}
    assert used <= names, used - names
    # the catalog covers every tool a user would ask for by name
    internal = {"update_plan", "wait", "move_cursor", "mouse_click"}
    assert names - used - internal == set(), names - used - internal


def test_catalog_files_are_generated_from_source():
    shipped = json.loads((SHELL_DIR / "commands.json").read_text(encoding="utf-8"))
    assert shipped["groups"] == commands_catalog.as_json()
    doc = Path(__file__).resolve().parents[2] / "docs" / "COMMANDS.md"
    assert doc.read_text(encoding="utf-8") == commands_catalog.as_markdown()


def test_catalog_approval_notes_match_policy():
    """Every tool the catalog says 'asks' must actually need approval, and vice versa for L2+."""
    reg = build_registry([])
    auto = load_config().security.auto_approve_level
    for g in commands_catalog.CATALOG:
        for say, _does, tools, asks in g["items"]:
            levels = [int(reg.get(t).risk) for t in tools]
            # unconditional notes; conditional ones ("Asks for buttons like Buy…") are decided at runtime
            if asks in ("Asks first", "Always asks") or asks.startswith(("Asks first (", "Always asks,")):
                assert any(lv > auto for lv in levels), say
            if any(lv > auto for lv in levels) and len(tools) == 1:
                assert asks, f"{say!r} uses a tool that asks but the catalog doesn't say so"


def test_shell_files_present():
    for name in ("shell.qml", "Backend.qml", "Theme.qml", "Capsule.qml", "DropCard.qml", "Sidebar.qml",
                 "ChatPage.qml", "CommandsPage.qml", "ActivityPage.qml", "SettingsPage.qml", "ApprovalView.qml"):
        assert (SHELL_DIR / name).is_file(), name
    backend = (SHELL_DIR / "Backend.qml").read_text()
    # the shell only ever talks to the private Unix socket
    assert "nexus/shell.sock" in backend and "http" not in backend.lower()
    # approval buttons never take keyboard focus (a stray Enter must not approve)
    assert "keyboardFocus" not in (SHELL_DIR / "ApprovalView.qml").read_text()
    assert "WlrKeyboardFocus.None" in (SHELL_DIR / "shell.qml").read_text()


def test_ui_config_validation():
    cfg = load_config()
    assert cfg.ui.frontend == "shell" and cfg.ui.shell_position == "top-right"
    cfg.ui.frontend = "floating"
    with pytest.raises(ConfigError):
        validate(cfg)
    cfg.ui.frontend = "window"
    cfg.ui.shell_position = "middle"
    with pytest.raises(ConfigError):
        validate(cfg)


def test_cli_flags_and_push_to_talk_does_not_open_sidebar(short_runtime_dir):
    from nexus.app.cli import _parser
    from nexus.app.control import ControlServer

    args = _parser().parse_args(["--window"])
    assert args.window
    args = _parser().parse_args(["--no-shell"])
    assert args.no_shell

    class Voice:
        mode = "sleep"
        activated = False

        async def activate(self):
            Voice.activated = True

    async def go():
        rt = FakeRuntime()
        rt.voice = Voice()
        seen = []
        rt.services.bus.bind_loop(asyncio.get_running_loop())
        rt.services.bus.subscribe("control.command", lambda e: seen.append(e.payload["command"]))
        reply = await ControlServer(rt).dispatch("activate", {})
        await asyncio.sleep(0.05)
        return reply, seen

    reply, seen = asyncio.run(go())
    assert reply["ok"] and Voice.activated and seen == ["listen"]


def test_island_connection_does_not_count_as_the_shell(tmp_path, monkeypatch):
    """tide-island connects to the socket too; the daemon must still launch the NEXUS shell."""
    import asyncio as aio
    import json as js
    import types

    from nexus.ui import shell_server as ss

    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))

    async def go():
        s = make_services()
        rt = types.SimpleNamespace(services=s, voice=None, orchestrator=types.SimpleNamespace(
            conversation=types.SimpleNamespace(conversation_id=s.store.create_conversation())))
        server = ss.ShellServer(rt)
        await server.start()
        try:
            r, w = await aio.open_unix_connection(str(ss.socket_path()))
            await r.readline()  # hello
            w.write(js.dumps({"cmd": "island"}).encode() + b"\n")
            await w.drain()
            await aio.sleep(1.2)
            island_counted = server.client_connected.is_set()
            r2, w2 = await aio.open_unix_connection(str(ss.socket_path()))
            await r2.readline()
            await aio.sleep(1.2)
            shell_counted = server.client_connected.is_set()
            w.close(); w2.close()
            return island_counted, shell_counted
        finally:
            await server.stop()

    island_counted, shell_counted = aio.run(go())
    assert not island_counted and shell_counted
