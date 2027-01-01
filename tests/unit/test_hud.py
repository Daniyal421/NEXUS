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
    assert asyncio.run(t.gpu()) == {"asleep": True, "detail": "asleep"} and not called


def test_gpu_ring_counts_the_integrated_gpu(monkeypatch):
    """Hybrid laptop: the AMD iGPU draws the screen while the NVIDIA card sleeps."""
    nv, amd = "/sys/bus/pci/devices/0000:01:00.0", "/sys/class/drm/card1/device"
    files = {f"{nv}/vendor": "0x10de", f"{nv}/class": "0x030000", f"{nv}/power/runtime_status": "suspended",
             f"{amd}/vendor": "0x1002", f"{amd}/power/runtime_status": "active", f"{amd}/gpu_busy_percent": "37"}
    _fake_fs(monkeypatch, files, {"/sys/bus/pci/devices/*": [nv],
                                  "/sys/class/drm/card*/device/gpu_busy_percent": [f"{amd}/gpu_busy_percent"]})
    called = []
    monkeypatch.setattr(tm.asyncio, "create_subprocess_exec", lambda *a, **k: called.append(a))
    t = tm.Telemetry()
    g = asyncio.run(t.gpu())
    assert g["pct"] == 37 and not g["asleep"] and g["detail"] == "NVIDIA asleep" and not called

    async def awake(self):
        return {"asleep": False, "pct": 5.0, "vram_gb": 2.7, "vram_total_gb": 4.0, "temp": 60.0}
    monkeypatch.setattr(tm.Telemetry, "_nvidia", awake)
    g = asyncio.run(t.gpu())
    assert g["pct"] == 37 and g["detail"] == "NVIDIA 5% · 2.7 GB"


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
    for name in ("Hud.qml", "HudView.qml", "HudFrame.qml", "Reactor.qml", "Ring.qml", "Glass.qml", "shaders/orb.frag", "shaders/orb.frag.qsb", "fonts/Inter-Regular.ttf", "fonts/Inter-OFL.txt", "Sfx.qml"):
        assert (SHELL_DIR / name).is_file(), name
    for name in ("open", "listen", "done", "error", "boot"):
        assert (SHELL_DIR / "sounds" / f"{name}.wav").is_file(), name
    hud = (SHELL_DIR / "Hud.qml").read_text()
    # summoned by voice it never takes the keyboard, and clicks pass through except on an approval
    assert "WlrKeyboardFocus.None" in hud and "approvalOnly" in hud
    # sounds have an off switch
    assert "Backend.hudSounds" in (SHELL_DIR / "Sfx.qml").read_text()


def test_macos_parsers():
    assert tm.mac_cpu("  12.5\n  3.0\n 0.0\n 50.5\n", 2) == 33.0
    vm = ('Mach Virtual Memory Statistics: (page size of 16384 bytes)\n'
          'Pages free:                               10000.\nPages active:                            262144.\n'
          'Pages wired down:                         131072.\nPages occupied by compressor:              65536.\n')
    assert tm.mac_memory(vm, str(16 * 2**30)) == {"used_gb": 7.0, "total_gb": 16.0, "pct": 43.8}
    assert tm.mac_battery("Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1)\t76%; discharging; 4:12 remaining") == \
        {"pct": 76, "charging": False, "watts": None}
    assert tm.mac_battery("Now drawing from 'AC Power'")  is None
    ns = ("Name       Mtu   Network       Address            Ipkts Ierrs     Ibytes    Opkts Oerrs     Obytes  Coll\n"
          "lo0        16384 <Link#1>                        100     0      5000      100     0      5000     0\n"
          "en0        1500  <Link#6>    aa:bb:cc:dd:ee:ff   900     0    204800      500     0    102400     0\n"
          "en0        1500  192.168.1     192.168.1.5        900     -    204800      500     -    102400     -\n")
    assert tm.mac_net_bytes(ns) == (204800, 102400)
    assert tm.mac_uptime("{ sec = 1000, usec = 0 } Thu Jan  1", 4600.0) == 3600
