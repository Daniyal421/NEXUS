import asyncio
import json
import os

import pytest

from nexus.desktop.base import make_desktop, session_desktop
from nexus.desktop.kwin import KWin, KWinError, shortcut_sequence, window_from


def test_session_detection():
    assert session_desktop({"HYPRLAND_INSTANCE_SIGNATURE": "x"}) == "hyprland"
    assert session_desktop({"XDG_CURRENT_DESKTOP": "KDE"}) == "kde"
    assert session_desktop({"DESKTOP_SESSION": "plasma"}) == "kde"
    assert session_desktop({"XDG_CURRENT_DESKTOP": "Hyprland"}) == "hyprland"
    assert session_desktop({"XDG_CURRENT_DESKTOP": "GNOME"}) == ""


def test_make_desktop_picks_backend():
    assert isinstance(make_desktop("kde"), KWin)
    assert make_desktop("hyprland").name == "Hyprland"


def test_shortcut_sequence():
    assert shortcut_sequence(["CTRL", "SHIFT"], "t") == ["29:1", "42:1", "20:1", "20:0", "42:0", "29:0"]
    assert shortcut_sequence([], "Return") == ["28:1", "28:0"]
    assert shortcut_sequence(["SUPER"], "1") == ["125:1", "2:1", "2:0", "125:0"]
    with pytest.raises(KWinError):
        shortcut_sequence(["HYPER"], "a")
    with pytest.raises(KWinError):
        shortcut_sequence([], "a;rm")


def test_window_mapping():
    d = {"id": "{0b6a5c3e-0000-4000-8000-000000000001}", "title": "Notes", "cls": "kate", "pid": 9,
         "desktop": "Desktop 2", "desktopNo": 2, "x": 1, "y": 2, "w": 300, "h": 200, "active": True}
    w = window_from(d, 0)
    assert (w.app_class, w.workspace, w.workspace_id, w.size, w.to_dict().get("focused")) == ("kate", "Desktop 2", 2, (300, 200), True)
    hidden = window_from({**d, "minimized": True, "skip": True}, 3)
    assert hidden.workspace == "special:nexus"  # what the browser checks for "tucked away"


def test_kwin_rejects_bad_ids():
    k = KWin()
    with pytest.raises(KWinError):
        asyncio.run(k.focus("0xdeadbeef; workspace.windowList()"))


def test_tcp_peer_uid(tmp_path):
    table = tmp_path / "tcp"
    table.write_text(
        "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
        "   0: 0100007F:B8A1 0100007F:BAE9 01 00000000:00000000 00:00000000 00000000  1000        0 1\n")
    from nexus.ui.ws_bridge import tcp_peer_uid

    assert tcp_peer_uid(0xBAE9, 0xB8A1, str(table)) == 1000
    assert tcp_peer_uid(0xBAE9, 0x1111, str(table)) is None


@pytest.fixture
def bridge_env(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    return tmp_path


def test_ws_bridge_token_and_relay(bridge_env):
    pytest.importorskip("websockets")
    from websockets.asyncio.client import connect
    from websockets.exceptions import ConnectionClosed, InvalidStatus

    from nexus.ui.ws_bridge import WebSocketBridge, info_path

    sock = bridge_env / "shell.sock"

    async def main():
        async def echo(reader, writer):  # stands in for the shell socket
            while line := await reader.readline():
                msg = json.loads(line)
                writer.write((json.dumps({"t": "echo", "got": msg}) + "\n").encode())
                await writer.drain()

        server = await asyncio.start_unix_server(echo, str(sock))
        bridge = WebSocketBridge(sock, port=0)
        await bridge.start()
        info = json.loads(info_path().read_text())
        assert oct(os.stat(info_path()).st_mode & 0o777) == "0o600"
        url = f"ws://127.0.0.1:{info['port']}"

        async with connect(url) as ws:  # wrong token: closed
            await ws.send(json.dumps({"token": "nope"}))
            with pytest.raises(ConnectionClosed):
                await asyncio.wait_for(ws.recv(), 3)

        async with connect(url) as ws:  # right token: relayed both ways
            await ws.send(json.dumps({"token": info["token"]}))
            await ws.send(json.dumps({"cmd": "hello"}))
            reply = json.loads(await asyncio.wait_for(ws.recv(), 3))
            assert reply == {"t": "echo", "got": {"cmd": "hello"}}

        with pytest.raises(InvalidStatus):  # a web page can't connect
            async with connect(url, origin="https://evil.example"):
                pass

        await bridge.stop()
        assert not info_path().exists()
        server.close()

    asyncio.run(main())
