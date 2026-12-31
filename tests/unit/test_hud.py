"""The fullscreen HUD: live system numbers for its rings, and its switches in Settings."""
from __future__ import annotations

import asyncio
import tomllib

import nexus.ui.telemetry as tm
from nexus.ui.shell_server import ShellServer, SHELL_DIR
from tests.unit.test_shell_frontend import FakeRuntime, _client, short_runtime_dir  # noqa: F401


def _fake_fs(monkeypatch, files: dict[str, str], globs: dict[str, list[str]] | None = None):
    monkeypatch.setattr(tm, "_read", lambda path: files.get(str(path), ""))
    monkeypatch.setattr(tm.glob, "glob", lambda pattern: (globs or {}).get(pattern, []))


def test_cpu_is_a_delta_between_reads(monkeypatch):
    files = {"/proc/stat": "cpu  100 0 100 800 0 0 0 0"}
    _fake_fs(monkeypatch, files)
    t = tm.Telemetry()
    assert t.cpu() is None                       # first read has nothing to compare with
    files["/proc/stat"] = "cpu  150 0 150 900 0 0 0 0"   # +100 busy, +100 idle
    assert t.cpu() == 50.0


def test_memory_and_battery(monkeypatch):
    _fake_fs(monkeypatch, {
        "/proc/meminfo": "MemTotal:       16777216 kB\nMemFree: 1 kB\nMemAvailable:    8388608 kB",
        "/sys/class/power_supply/BAT0/capacity": "42",
        "/sys/class/power_supply/BAT0/status": "Discharging",
        "/sys/class/power_supply/BAT0/current_now": "1000000",
        "/sys/class/power_supply/BAT0/voltage_now": "12000000",
    }, {"/sys/class/power_supply/BAT*": ["/sys/class/power_supply/BAT0"]})
    assert tm.Telemetry.memory() == {"used_gb": 8.0, "total_gb": 16.0, "pct": 50.0}
    # no power_now: watts come from current x voltage
    assert tm.Telemetry.battery() == {"pct": 42, "charging": False, "watts": 12.0}


def test_network_skips_virtual_links(monkeypatch):
    head = "Inter-|   Receive\n face |bytes\n"
    row = lambda n, rx, tx: f"{n}: {rx} 0 0 0 0 0 0 0 {tx} 0 0 0 0 0 0 0\n"
    files = {"/proc/net/dev": head + row("wlan0", 0, 0) + row("docker0", 0, 0) + row("tailscale0", 0, 0)}
    _fake_fs(monkeypatch, files)
    clock = iter([100.0, 101.0])
    monkeypatch.setattr(tm.time, "monotonic", lambda: next(clock))
    t = tm.Telemetry()
    assert t.network() is None
    files["/proc/net/dev"] = head + row("wlan0", 2048, 1024) + row("docker0", 10**9, 10**9) + row("tailscale0", 10**9, 0)
    assert t.network() == {"down_kbs": 2.0, "up_kbs": 1.0}


def test_sleeping_gpu_is_not_woken(monkeypatch):
    dev = "/sys/bus/pci/devices/0000:01:00.0"
    _fake_fs(monkeypatch, {f"{dev}/vendor": "0x10de", f"{dev}/class": "0x030000",
                           f"{dev}/power/runtime_status": "suspended"},
             {"/sys/bus/pci/devices/*": [dev]})
    called = []
    monkeypatch.setattr(tm.asyncio, "create_subprocess_exec", lambda *a, **k: called.append(a))
    t = tm.Telemetry()
    assert asyncio.run(t.gpu()) == {"asleep": True} and not called


def test_snapshot_has_every_field():
    snap = asyncio.run(tm.Telemetry().snapshot())
    assert set(snap) == {"cpu", "mem", "bat", "temp", "net", "gpu", "load", "uptime_s"}


def test_hud_streams_numbers_and_saves_its_switches(short_runtime_dir, monkeypatch):  # noqa: F811
    async def fake_snapshot(self):
        return {"cpu": 12.5, "mem": None, "bat": None, "temp": None, "net": None, "gpu": None, "load": 0.1, "uptime_s": 5}
    monkeypatch.setattr(tm.Telemetry, "snapshot", fake_snapshot)

    async def go():
        rt = FakeRuntime()
        s = rt.services
        s.bus.bind_loop(asyncio.get_running_loop())
        server = ShellServer(rt)
        await server.start()
        read, send, writer = await _client()
        hello = await read("hello")
        assert hello["hudOnWake"] is True and hello["hudBoot"] is True and hello["hudSounds"] is True

        # numbers flow only while the HUD is open
        send({"cmd": "hud", "open": True})
        assert (await read("sys"))["cpu"] == 12.5
        send({"cmd": "hud", "open": False})
        await asyncio.sleep(0.05)
        assert server._hud_open is False

        # a switch is saved to config.toml, keeping what was already there
        cfg = s.config.paths.config_file
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text("# mine\n[ui]\nposition = \"top-right\"\n", encoding="utf-8")
        send({"cmd": "hud_pref", "key": "sounds", "on": False})
        prefs = await read("hud_prefs")
        assert prefs["hudSounds"] is False and prefs["hudOnWake"] is True
        text = cfg.read_text(encoding="utf-8")
        assert text.startswith("# mine") and tomllib.loads(text)["ui"] == {"position": "top-right", "hud_sounds": False}

        # only the three known switches can be written
        send({"cmd": "hud_pref", "key": "../../etc", "on": True})
        send({"cmd": "hud", "open": False})
        await asyncio.sleep(0.05)
        assert "etc" not in cfg.read_text(encoding="utf-8")

        writer.close()
        await server.stop()

    asyncio.run(go())


def test_hud_files_and_safety():
    for name in ("Hud.qml", "HudView.qml", "HudFrame.qml", "Reactor.qml", "Gauge.qml", "Sfx.qml"):
        assert (SHELL_DIR / name).is_file(), name
    for name in ("open", "listen", "done", "error", "boot"):
        assert (SHELL_DIR / "sounds" / f"{name}.wav").is_file(), name
    hud = (SHELL_DIR / "Hud.qml").read_text()
    # summoned by voice it never takes the keyboard, and clicks pass through except on an approval
    assert "WlrKeyboardFocus.None" in hud and "approvalOnly" in hud
    # sounds have an off switch
    assert "Backend.hudSounds" in (SHELL_DIR / "Sfx.qml").read_text()
