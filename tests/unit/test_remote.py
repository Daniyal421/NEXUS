"""The phone app: pairing, the server's locks, the command allow-list, and Away mode."""
from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

import pytest

from nexus.remote.devices import MAX_FAILURES, DeviceStore, normalize_code


# ── pairing ──────────────────────────────────────────────────────────────
def test_pairing_code_works_once_and_only_hashes_are_stored(tmp_path):
    store = DeviceStore(tmp_path / "devices.json")
    code = store.new_code()
    assert len(normalize_code(code)) == 8 and "-" in code
    got = store.pair(code.lower().replace("-", " "), "My  iPhone")  # typed loosely
    assert got is not None
    dev, token = got
    assert dev.name == "My iPhone" and len(token) > 30
    assert store.pair(code, "again") is None  # one use only
    raw = (tmp_path / "devices.json").read_text()
    assert token not in raw and dev.token_hash in raw
    assert (tmp_path / "devices.json").stat().st_mode & 0o077 == 0
    again = DeviceStore(tmp_path / "devices.json")  # survives a restart
    assert again.authenticate(token).id == dev.id
    assert again.authenticate("nope") is None
    assert again.revoke(dev.id) and again.authenticate(token) is None


def test_expired_code_and_lockout(tmp_path, monkeypatch):
    store = DeviceStore(tmp_path / "d.json")
    code = store.new_code()
    monkeypatch.setattr(time, "time", lambda: 10**10)
    assert store.pair(code, "late") is None
    monkeypatch.undo()
    for _ in range(MAX_FAILURES):
        store.authenticate("wrong")
    code = store.new_code()
    assert store.locked() and store.pair(code, "right code, but locked") is None


# ── the server ───────────────────────────────────────────────────────────
class FakeShell:
    """Stands in for the shell socket: records what the phone relay forwards."""

    def __init__(self, path):
        self.path, self.got, self.server = path, [], None

    async def start(self):
        async def handle(reader, writer):
            writer.write(b'{"t":"hello","state":"idle","conversation":[],"configFile":"/x"}\n')
            await writer.drain()
            while line := await reader.readline():
                msg = json.loads(line)
                self.got.append(msg)
                if msg.get("cmd") == "submit":
                    writer.write(json.dumps({"t": "reply", "text": "ok: " + msg["text"]}).encode() + b"\n")
                    writer.write(b'{"t":"level","mic":0.5}\n')
                    await writer.drain()

        self.server = await asyncio.start_unix_server(handle, path=str(self.path))


def _runtime(tmp_path):
    from tests.helpers import make_services

    s = make_services(remote__port=0)
    return SimpleNamespace(services=s, voice=None)


async def _serve(tmp_path, monkeypatch):
    from nexus.remote import server as srv
    from nexus.ui import shell_server

    sock = tmp_path / "s.sock"
    monkeypatch.setattr(shell_server, "socket_path", lambda: sock)
    monkeypatch.setattr(srv, "tailscale_name", lambda: "")
    shell = FakeShell(sock)
    await shell.start()
    rt = _runtime(tmp_path)
    remote = srv.RemoteServer(rt)
    assert await remote.start()
    port = next(iter(remote._server.sockets)).getsockname()[1]
    return remote, shell, rt, port


async def _http(port, path, host="127.0.0.1"):
    r, w = await asyncio.open_connection("127.0.0.1", port)
    w.write(f"GET {path} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode())
    await w.drain()
    data = await r.read()
    w.close()
    head, _, body = data.partition(b"\r\n\r\n")
    return head.decode(), body


def test_http_serves_the_app_with_locks(tmp_path, monkeypatch):
    async def go():
        remote, shell, _rt, port = await _serve(tmp_path, monkeypatch)
        try:
            head, body = await _http(port, "/")
            assert " 200 " in head.splitlines()[0] and b"<title>NEXUS</title>" in body
            assert "content-security-policy: default-src 'self'" in head.lower()
            head, _ = await _http(port, "/manifest.webmanifest")
            assert "application/manifest+json" in head
            head, _ = await _http(port, "/../server.py")
            assert " 404 " in head.splitlines()[0]
            head, _ = await _http(port, "/%2e%2e/devices.py")
            assert " 404 " in head.splitlines()[0]
            head, _ = await _http(port, "/", host="evil.example")  # DNS rebinding
            assert " 421 " in head.splitlines()[0]
            head, _ = await _http(port, "/", host="laptop.tail1234.ts.net")  # tailscale serve's Host
            assert " 200 " in head.splitlines()[0]
        finally:
            await remote.stop()
            shell.server.close()

    asyncio.run(go())


def test_pair_auth_and_command_allow_list(tmp_path, monkeypatch):
    from websockets.asyncio.client import connect
    from websockets.exceptions import InvalidStatus

    async def go():
        remote, shell, rt, port = await _serve(tmp_path, monkeypatch)
        url = f"ws://127.0.0.1:{port}/ws"
        try:
            with pytest.raises(InvalidStatus):  # another web page can't open it
                async with connect(url, origin="https://evil.example"):
                    pass
            async with connect(url) as ws:  # a wrong code
                await ws.send(json.dumps({"t": "pair", "code": "AAAA-AAAA", "name": "x"}))
                assert json.loads(await ws.recv())["t"] == "pair_failed"
            code = remote.pair_info()["code"]
            async with connect(url) as ws:
                await ws.send(json.dumps({"t": "pair", "code": code, "name": "Test phone"}))
                paired = json.loads(await ws.recv())
                assert paired["t"] == "paired"
                token = paired["token"]
            async with connect(url, origin=f"http://127.0.0.1:{port}") as ws:
                await ws.send(json.dumps({"t": "auth", "token": token}))
                seen = []
                for _ in range(3):
                    seen.append(json.loads(await ws.recv()))
                kinds = [m["t"] for m in seen]
                assert "authed" in kinds and "sys" in kinds and "hello" in kinds
                assert all("configFile" not in m for m in seen)
                await ws.send(json.dumps({"cmd": "panel", "open": True}))        # not for phones
                await ws.send(json.dumps({"cmd": "library", "action": "add", "paths": ["/etc/passwd"]}))
                await ws.send(json.dumps({"cmd": "remote", "action": "pair"}))  # can't pair more phones
                await ws.send(json.dumps({"cmd": "submit", "text": "hello there"}))
                reply = json.loads(await asyncio.wait_for(ws.recv(), 3))
                assert reply == {"t": "reply", "text": "ok: hello there"}  # and the mic level was dropped
                remote.devices.set_can_approve(paired["device"]["id"], False)
                await ws.send(json.dumps({"cmd": "approve", "id": "abc", "approved": True}))
                warn = json.loads(await asyncio.wait_for(ws.recv(), 3))
                assert warn["t"] == "toast" and "laptop" in warn["text"]
            cmds = [m.get("cmd") for m in shell.got]
            assert cmds == ["remote", "remote", "submit"]  # each session introduces itself; the rest were refused
            audit = rt.services.config.paths.audit_log.read_text()
            assert '"remote_paired"' in audit and '"remote_approval"' in audit and '"accepted": false' in audit
            async with connect(url) as ws:  # unknown token
                await ws.send(json.dumps({"t": "auth", "token": "x" * 40}))
                assert json.loads(await ws.recv())["t"] == "auth_failed"
        finally:
            await remote.stop()
            shell.server.close()

    asyncio.run(go())


def test_phone_voice_is_transcribed_and_submitted(tmp_path, monkeypatch):
    import numpy as np
    from websockets.asyncio.client import connect

    async def go():
        remote, shell, rt, port = await _serve(tmp_path, monkeypatch)
        heard = {}

        class STT:
            available = True

            async def transcribe(self, audio, rate, prompt=""):
                heard["n"], heard["rate"] = len(audio), rate
                return "lock my computer"

        rt.services.stt = STT()
        rt.services.config.remote.speak_replies = False
        code = remote.pair_info()["code"]
        try:
            async with connect(f"ws://127.0.0.1:{port}/ws") as ws:
                await ws.send(json.dumps({"t": "pair", "code": code, "name": "p"}))
                for _ in range(4):
                    await ws.recv()
                await ws.send(json.dumps({"t": "audio_start", "rate": 16000}))
                await ws.send((np.zeros(16000, dtype=np.int16)).tobytes())
                await ws.send(json.dumps({"t": "audio_end"}))
                msgs = []
                while not any(m.get("t") == "reply" for m in msgs):
                    msgs.append(json.loads(await asyncio.wait_for(ws.recv(), 3)))
                assert {"t": "heard", "text": "lock my computer", "final": True} in msgs
            assert heard == {"n": 16000, "rate": 16000}
            assert {"cmd": "submit", "text": "lock my computer"} in shell.got
        finally:
            await remote.stop()
            shell.server.close()

    asyncio.run(go())


# ── Away mode ────────────────────────────────────────────────────────────
def test_power_status_reads_sysfs(tmp_path, monkeypatch):
    from nexus.companion import away as away_mod
    from nexus.companion.away import power_status

    monkeypatch.setattr(away_mod, "IS_MAC", False)  # the Linux (sysfs) path, on any OS

    bat, ac = tmp_path / "BAT0", tmp_path / "AC"
    bat.mkdir()
    ac.mkdir()
    for k, v in {"type": "Battery", "capacity": "64", "status": "Discharging", "power_now": "7300000"}.items():
        (bat / k).write_text(v)
    (ac / "type").write_text("Mains")
    (ac / "online").write_text("0")
    p = power_status(str(tmp_path))
    assert p["battery"] == 64 and p["watts"] == 7.3 and p["ac"] is False and not p["charging"]


def test_away_mode_enters_and_restores_everything(monkeypatch):
    from nexus.companion import away as away_mod

    monkeypatch.setattr(away_mod, "IS_MAC", False)  # checks the Linux commands, on any OS
    from tests.helpers import make_services

    s = make_services()
    s.config.away.screen = "off"  # the blank-screen mode
    ran, screen = [], []

    async def fake_run(argv, **kw):
        ran.append(argv)
        return SimpleNamespace(ok=True, stdout="", stderr="")

    async def fake_screen(desktop, on):
        screen.append(on)
        return True

    class Popen:
        def __init__(self, argv, **kw):
            ran.append(argv)
            self.alive = True

        def poll(self):
            return None if self.alive else 0

        def terminate(self):
            self.alive = False

        def wait(self, t=None):
            return 0

    monkeypatch.setattr(away_mod.process, "run", fake_run)
    monkeypatch.setattr(away_mod, "screen_power", fake_screen)
    monkeypatch.setattr(away_mod.subprocess, "Popen", Popen)
    monkeypatch.setattr(away_mod, "_profile", lambda: "performance")
    monkeypatch.setattr(away_mod, "_kbd_leds", lambda: ["tpacpi::kbd_backlight"])
    monkeypatch.setattr(away_mod, "_read", lambda p: "2")
    monkeypatch.setattr(away_mod.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(away_mod.asyncio, "sleep", _no_sleep)

    voice = {"on": True}

    class RT:
        voice = object()

        async def stop_voice(self):
            voice["on"] = False

        async def start_voice(self):
            voice["on"] = True
            return True

    rt = RT()

    async def lock_ok(self):
        return True

    monkeypatch.setattr(away_mod.AwayMode, "_lock_screen", lock_ok)
    monkeypatch.setattr(away_mod.AwayMode, "_watch", _never)
    mode = away_mod.AwayMode(s, rt)
    keep = s.config.ai.keep_alive

    async def go():
        assert await mode.enter(by="phone")
        assert mode.on and not voice["on"] and s.config.ai.keep_alive == "20s"
        assert ["powerprofilesctl", "set", "power-saver"] in ran
        assert any(a[:2] == ["systemd-inhibit", "--what=sleep:idle:handle-lid-switch"] for a in ran)
        assert ["brightnessctl", "-q", "-d", "tpacpi::kbd_backlight", "set", "0"] in ran
        assert screen == [False] and "screen locked" in mode.steps
        assert mode.info()["on"] and "Away mode" in mode.lock_line()
        assert await mode.leave(by="phone")
        assert ["powerprofilesctl", "set", "performance"] in ran
        assert ["brightnessctl", "-q", "-d", "tpacpi::kbd_backlight", "set", "2"] in ran
        assert screen == [False, True] and voice["on"] and s.config.ai.keep_alive == keep
        assert mode._inhibit is None

    asyncio.run(go())
    audit = s.config.paths.audit_log.read_text()
    assert audit.count('"away_mode"') == 2


def test_battery_budget_pauses_agents(monkeypatch):
    from nexus.companion import away as away_mod
    from tests.helpers import make_services

    s = make_services(away__min_battery=20)
    paused, told = [], []

    class Agents:
        def active(self):
            return [SimpleNamespace(id="r1", state="running")]

        async def pause(self, rid):
            paused.append(rid)
            return True

    s.extras["agent"] = Agents()
    monkeypatch.setattr(away_mod, "power_status", lambda: {"battery": 15, "ac": False, "charging": False, "watts": 6.0, "profile": ""})
    mode = away_mod.AwayMode(s, SimpleNamespace(voice=None))
    mode.on, mode._last_sample = True, time.time() - 3600

    async def tell(text):
        told.append(text)

    mode._tell = tell
    asyncio.run(mode._budget())
    assert paused == ["r1"] and mode.paused_agents == ["r1"] and "15 %" in told[0]
    assert 5.9 < mode.energy_wh < 6.1


async def _no_sleep(*a, **k):
    return None


async def _never(self):
    await asyncio.Event().wait()


def _away_lock_setup(monkeypatch, tmp_path, starts: bool):
    from nexus.companion import away as away_mod
    from nexus.companion import lockscreen
    from tests.helpers import make_services

    monkeypatch.setattr(away_mod, "IS_MAC", False)
    monkeypatch.setattr(away_mod.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "test")
    monkeypatch.setattr("nexus.core.paths.runtime_dir", lambda: tmp_path)
    monkeypatch.setattr(away_mod.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(away_mod, "power_status", lambda *a: {"battery": 64, "charging": False, "ac": False, "watts": 7.3, "profile": ""})
    wall = tmp_path / "wall.png"
    wall.write_bytes(b"x")

    async def palette(self):
        return {"ok": True, "accent": "#D864B0", "path": str(wall)}

    monkeypatch.setattr(away_mod.AwayMode, "_palette", palette)
    spawned, locked = [], {"v": False}

    def spawn(argv, **kw):
        spawned.append(argv)
        locked["v"] = starts

    monkeypatch.setattr(away_mod.process, "spawn_detached", spawn)
    monkeypatch.setattr(lockscreen, "locker_running", lambda: locked["v"])
    mode = away_mod.AwayMode(make_services(), SimpleNamespace(voice=None))
    mode.since = __import__("time").time() - 75 * 60
    return mode, spawned


def test_away_screen_renders_its_own_hyprlock_config(monkeypatch, tmp_path):
    mode, spawned = _away_lock_setup(monkeypatch, tmp_path, starts=True)
    assert asyncio.run(mode._away_lock())
    conf_path = tmp_path / "away-hyprlock.conf"
    assert spawned == [["hyprlock", "--config", str(conf_path)]]
    conf = conf_path.read_text()
    assert not any(tok in conf for tok in ("@ACCENT@", "@BACKGROUND@", "@STATUS@", "@NOW@"))
    assert (tmp_path / "away-now.txt").is_file()
    assert "rgba(d864b0ff)" in conf and "blur_passes = 0" in conf and "enabled = false" in conf
    assert str(tmp_path / "away-status.txt") in conf
    status = (tmp_path / "away-status.txt").read_text()
    assert "64 %" in status and "7.3 W" in status and "away 1 h 15 min" in status
    assert oct(conf_path.stat().st_mode & 0o777) == "0o600"


def test_away_screen_falls_back_when_hyprlock_doesnt_start(monkeypatch, tmp_path):
    mode, spawned = _away_lock_setup(monkeypatch, tmp_path, starts=False)
    assert asyncio.run(mode._away_lock()) is False
    assert spawned  # it tried; the caller then uses the normal lock screen


def test_away_closes_only_its_own_idle_browser(monkeypatch):
    from nexus.companion import away as away_mod
    from tests.helpers import make_services

    s = make_services()
    quits = []

    class B:
        own_profile = True

        async def quit(self):
            quits.append(1)
            return True

    s.browser = B()
    playing = {"v": "Stopped\n"}

    async def fake_run(argv, **kw):
        return SimpleNamespace(ok=True, stdout=playing["v"], stderr="")

    monkeypatch.setattr(away_mod.process, "run", fake_run)
    monkeypatch.setattr(away_mod.shutil, "which", lambda n: f"/usr/bin/{n}")
    mode = away_mod.AwayMode(s, SimpleNamespace(voice=None))
    assert asyncio.run(mode._close_browser()) and quits == [1]
    playing["v"] = "Playing\n"                       # a song on loop keeps playing
    assert asyncio.run(mode._close_browser()) is False and quits == [1]
    playing["v"] = "Stopped\n"
    s.browser.own_profile = False                     # your everyday Zen: never
    assert asyncio.run(mode._close_browser()) is False and quits == [1]


def test_away_wakes_on_input_and_screen_goes_off_when_idle(monkeypatch):
    from nexus.companion import away as away_mod
    from nexus.companion import lockscreen
    from tests.helpers import make_services

    s = make_services()
    s.config.away.screen = "off"  # the blank-screen mode
    s.desktop = SimpleNamespace(name="Hyprland")
    ran, screen = [], []

    async def fake_run(argv, **kw):
        ran.append(argv)
        out = "bool: false\nset: false" if argv[1] == "getoption" else "ok"
        return SimpleNamespace(ok=True, stdout=out, stderr="")

    async def fake_screen(desktop, on):
        screen.append(on)
        return True

    monkeypatch.setattr(away_mod, "IS_MAC", False)
    monkeypatch.setattr(away_mod.process, "run", fake_run)
    monkeypatch.setattr(away_mod, "screen_power", fake_screen)
    monkeypatch.setattr(away_mod.shutil, "which", lambda n: f"/usr/bin/{n}")
    monkeypatch.setattr(lockscreen, "locker_running", lambda: True)
    mode = away_mod.AwayMode(s, SimpleNamespace(voice=None))

    async def go():
        assert await mode._wake_on_input(True)
        assert ["hyprctl", "eval", "hl.config({ misc = { key_press_enables_dpms = true, mouse_move_enables_dpms = true } })"] in ran
        mode.on = True
        await mode.screen_idle()
        assert screen == [False]
        assert await mode._wake_on_input(False)   # restored to what it was (off)
        assert ran[-1] == ["hyprctl", "eval", "hl.config({ misc = { key_press_enables_dpms = false, mouse_move_enables_dpms = false } })"]

    asyncio.run(go())


def test_away_now_lines_show_whats_running(monkeypatch):
    from nexus.companion import away as away_mod
    from tests.helpers import make_services

    s = make_services()
    s.extras["agent"] = SimpleNamespace(active=lambda: [SimpleNamespace(goal="Compare three keyboards", state="running")])
    monkeypatch.setattr(away_mod.shutil, "which", lambda n: None)
    mode = away_mod.AwayMode(s, SimpleNamespace(voice=None))
    assert mode.running_lines() == ["󰚩  Compare three keyboards"]
    s.extras["agent"] = SimpleNamespace(active=lambda: [])
    assert mode.running_lines() == ["Nothing running right now"]


def test_away_dims_and_keeps_the_screen_up(monkeypatch):
    """Default: the Away screen stays visible at low backlight; brightness comes back after."""
    from nexus.companion import away as away_mod
    from nexus.companion import lockscreen
    from tests.helpers import make_services

    s = make_services()
    s.desktop = SimpleNamespace(name="Hyprland")
    ran, screen = [], []

    async def fake_run(argv, **kw):
        ran.append(argv)
        out = "amdgpu_bl1,backlight,40000,61%,65535" if argv[:3] == ["brightnessctl", "-m", "-c"] else "ok"
        return SimpleNamespace(ok=True, stdout=out, stderr="")

    async def fake_screen(desktop, on):
        screen.append(on)
        return True

    async def lock_ok(self):
        return True

    monkeypatch.setattr(away_mod, "IS_MAC", False)
    monkeypatch.setattr(away_mod.process, "run", fake_run)
    monkeypatch.setattr(away_mod, "screen_power", fake_screen)
    monkeypatch.setattr(away_mod.shutil, "which", lambda n: f"/usr/bin/{n}")
    monkeypatch.setattr(away_mod.AwayMode, "_lock_screen", lock_ok)
    monkeypatch.setattr(lockscreen, "locker_running", lambda: True)
    mode = away_mod.AwayMode(s, SimpleNamespace(voice=None))

    async def go():
        assert await mode.enter(by="you")
        assert ["brightnessctl", "-q", "-c", "backlight", "set", "15%"] in ran
        assert any("dimmed" in st for st in mode.steps)
        assert not any(a[:2] == ["hyprctl", "eval"] for a in ran), "no screen-off wake settings in dim mode"
        await mode.screen_idle()
        assert False not in screen, "idle never blanks the screen in dim mode"
        await mode.leave(by="unlock")
        assert ["brightnessctl", "-q", "-c", "backlight", "set", "40000"] in ran

    asyncio.run(go())


def test_a_paired_phone_is_never_locked_out(tmp_path):
    store = DeviceStore(tmp_path / "d.json")
    dev, token = store.pair(store.new_code(), "phone")
    for _ in range(MAX_FAILURES):
        store.authenticate("wrong")
    assert store.locked() and store.pair(store.new_code(), "locked") is None  # pairing is still locked
    assert store.authenticate(token).id == dev.id                             # but the real phone gets in
    before = list(store._failures)
    assert store.authenticate("") is None and store._failures == before       # an empty try costs nothing
    assert store.known(token) and not store.known("wrong") and not store.known("")


def test_remember_cookie_keeps_the_phone_signed_in(tmp_path, monkeypatch):
    import http.client

    from websockets.asyncio.client import connect

    async def go():
        remote, shell, rt, port = await _serve(tmp_path, monkeypatch)
        url = f"ws://127.0.0.1:{port}/ws"

        def get(path, headers):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request("GET", path, headers={"Host": f"127.0.0.1:{port}", **headers})
            r = c.getresponse(); r.read(); c.close()
            return r.status, r.getheader("Set-Cookie", "")

        try:
            code = remote.pair_info()["code"]
            async with connect(url) as ws:
                await ws.send(json.dumps({"t": "pair", "code": code, "name": "Test phone"}))
                token = json.loads(await ws.recv())["token"]
            status, cookie = await asyncio.to_thread(get, "/remember", {"X-Nexus-Token": token})
            assert status == 204 and f"nexus_device={token}" in cookie
            assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=Strict" in cookie and "Max-Age=3456" in cookie
            status, cookie = await asyncio.to_thread(get, "/remember", {"X-Nexus-Token": "x" * 40})
            assert status == 401 and "Max-Age=0" in cookie and "x" * 40 not in cookie
            status, cookie = await asyncio.to_thread(get, "/forget", {})
            assert status == 204 and "Max-Age=0" in cookie
            # storage wiped, cookie still there: an empty token logs in through the cookie
            async with connect(url, additional_headers={"Cookie": f"nexus_device={token}"}) as ws:
                await ws.send(json.dumps({"t": "auth", "token": ""}))
                kinds = [json.loads(await ws.recv())["t"] for _ in range(3)]
                assert "authed" in kinds
            async with connect(url) as ws:  # neither: asked to pair, nothing counted against pairing
                await ws.send(json.dumps({"t": "auth", "token": ""}))
                assert json.loads(await ws.recv())["t"] == "auth_failed"
            assert not remote.devices.locked()
        finally:
            await remote.stop()
            shell.server.close()

    asyncio.run(go())
