"""Live system numbers for the HUD's rings: CPU, GPU, memory, battery, temperature, network.

Read only while the HUD is open, from cheap kernel files. The NVIDIA GPU is asked (nvidia-smi)
only when it's already awake: on a laptop, asking a sleeping dGPU would wake it and cost battery.
Linux reads kernel files; macOS asks the built-in tools (vm_stat, pmset, netstat, ps, sysctl).
Anything a system can't tell us is simply None.
"""
from __future__ import annotations

import asyncio
import glob
import os
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any


def _read(path: str | Path) -> str:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""


class Telemetry:
    def __init__(self) -> None:
        self._cpu_prev: tuple[int, int] | None = None
        self._net_prev: tuple[float, int, int] | None = None
        self._gpu_cache: tuple[float, dict[str, Any]] = (0.0, {})
        self._nv_pci = self._find_nvidia()
        self._busy_files = self._find_busy_files()

    # ── sources ──────────────────────────────────────────────────────────
    def cpu(self) -> float | None:
        line = _read("/proc/stat").split("\n", 1)[0].split()
        if len(line) < 5 or line[0] != "cpu":
            return None
        vals = [int(x) for x in line[1:]]
        idle, total = vals[3] + (vals[4] if len(vals) > 4 else 0), sum(vals)
        prev, self._cpu_prev = self._cpu_prev, (idle, total)
        if prev is None or total <= prev[1]:
            return None
        return round(100.0 * (1 - (idle - prev[0]) / (total - prev[1])), 1)

    @staticmethod
    def memory() -> dict[str, float] | None:
        info = {}
        for line in _read("/proc/meminfo").splitlines():
            k, _, v = line.partition(":")
            if k in ("MemTotal", "MemAvailable"):
                info[k] = int(v.split()[0]) / 1048576
        if len(info) < 2:
            return None
        used = info["MemTotal"] - info["MemAvailable"]
        return {"used_gb": round(used, 1), "total_gb": round(info["MemTotal"], 1),
                "pct": round(100 * used / info["MemTotal"], 1)}

    @staticmethod
    def battery() -> dict[str, Any] | None:
        for bat in sorted(glob.glob("/sys/class/power_supply/BAT*")):
            cap = _read(f"{bat}/capacity")
            if cap.isdigit():
                status = _read(f"{bat}/status")
                watts = None
                p = _read(f"{bat}/power_now")
                if p.isdigit():
                    watts = round(int(p) / 1e6, 1)
                else:
                    c, v = _read(f"{bat}/current_now"), _read(f"{bat}/voltage_now")
                    if c.isdigit() and v.isdigit():
                        watts = round(int(c) * int(v) / 1e12, 1)
                return {"pct": int(cap), "charging": status in ("Charging", "Full"), "watts": watts}
        return None

    @staticmethod
    def temperature() -> float | None:
        """The CPU package temperature (k10temp Tctl / coretemp Package), else the hottest zone."""
        best = None
        for hw in glob.glob("/sys/class/hwmon/hwmon*"):
            name = _read(f"{hw}/name")
            if name in ("k10temp", "coretemp", "zenpower"):
                for t in sorted(glob.glob(f"{hw}/temp*_input")):
                    v = _read(t)
                    if v.lstrip("-").isdigit():
                        return round(int(v) / 1000, 1)
        for z in glob.glob("/sys/class/thermal/thermal_zone*/temp"):
            v = _read(z)
            if v.lstrip("-").isdigit():
                best = max(best or 0, int(v) / 1000)
        return round(best, 1) if best else None

    def network(self) -> dict[str, float] | None:
        rx = tx = 0
        for line in _read("/proc/net/dev").splitlines()[2:]:
            name, _, rest = line.partition(":")
            name = name.strip()
            if name == "lo" or name.startswith(("docker", "br-", "veth", "virbr", "tailscale")):
                continue
            f = rest.split()
            if len(f) >= 9:
                rx += int(f[0])
                tx += int(f[8])
        now = time.monotonic()
        prev, self._net_prev = self._net_prev, (now, rx, tx)
        if prev is None or now <= prev[0]:
            return None
        dt = now - prev[0]
        return {"down_kbs": round(max(0, rx - prev[1]) / 1024 / dt, 1), "up_kbs": round(max(0, tx - prev[2]) / 1024 / dt, 1)}

    @staticmethod
    def _find_nvidia() -> str:
        for dev in glob.glob("/sys/bus/pci/devices/*"):
            if _read(f"{dev}/vendor") == "0x10de" and _read(f"{dev}/class").startswith("0x03"):
                return dev
        return ""

    @staticmethod
    def _find_busy_files() -> list[str]:
        """gpu_busy_percent of the other GPUs (AMD): on a hybrid laptop the integrated GPU draws the
        screen, so it's the one doing the visible work while the NVIDIA card sleeps or idles."""
        return sorted(f for f in glob.glob("/sys/class/drm/card*/device/gpu_busy_percent")
                      if _read(f.rsplit("/", 1)[0] + "/vendor") != "0x10de")

    async def _integrated_busy(self, samples: int = 15, interval: float = 0.025) -> float | None:
        """Average load over ~0.4 s. gpu_busy_percent is instantaneous and flips between 0 and 100
        from one moment to the next, so a single read made the ring look critical at random."""
        files = [f for f in self._busy_files
                 if _read(f.rsplit("/", 1)[0] + "/power/runtime_status") in ("active", "")]  # asleep: don't wake it
        if not files:
            return None
        sums = dict.fromkeys(files, 0.0)
        counts = dict.fromkeys(files, 0)
        for i in range(samples):
            for f in files:
                v = _read(f)
                if v.isdigit():
                    sums[f] += float(v)
                    counts[f] += 1
            if i < samples - 1:
                await asyncio.sleep(interval)
        vals = [sums[f] / counts[f] for f in files if counts[f]]
        return round(max(vals), 1) if vals else None

    async def gpu(self) -> dict[str, Any] | None:
        """The busiest GPU's load for the ring, and what the NVIDIA card is doing for its caption."""
        igpu = await self._integrated_busy()
        nv = await self._nvidia() if self._nv_pci else None
        if igpu is None and nv is None:
            return None
        if nv is None or nv.get("asleep"):
            if igpu is None:
                return {"asleep": True, "detail": "asleep"}
            return {"asleep": False, "pct": igpu, "igpu": igpu,
                    "detail": "NVIDIA asleep" if nv else "integrated"}
        data = dict(nv)
        data["igpu"] = igpu
        data["pct"] = max(nv["pct"], igpu or 0.0)
        data["detail"] = (f"NVIDIA {round(nv['pct'])}% · {nv['vram_gb']} GB" if igpu is not None
                          else f"{nv['vram_gb']} / {nv['vram_total_gb']} GB")
        return data

    async def _nvidia(self) -> dict[str, Any] | None:
        if _read(f"{self._nv_pci}/power/runtime_status") not in ("active", ""):
            return {"asleep": True}
        at, cached = self._gpu_cache
        if time.monotonic() - at < 3 and cached:
            return cached
        if not shutil.which("nvidia-smi"):
            return None
        try:
            proc = await asyncio.create_subprocess_exec(
                "nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu",
                "--format=csv,noheader,nounits", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            try:
                out, _ = await asyncio.wait_for(proc.communicate(), 3)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                return None
            util, used, total, temp = (float(x) for x in out.decode().split("\n")[0].split(","))
        except (OSError, ValueError):
            return None
        data = {"asleep": False, "pct": util, "vram_gb": round(used / 1024, 1), "vram_total_gb": round(total / 1024, 1),
                "temp": temp}
        self._gpu_cache = (time.monotonic(), data)
        return data

    async def snapshot(self) -> dict[str, Any]:
        if sys.platform == "darwin":
            return await self._mac_snapshot()
        return {"cpu": self.cpu(), "mem": self.memory(), "bat": self.battery(), "temp": self.temperature(),
                "net": self.network(), "gpu": await self.gpu(), "load": round(os.getloadavg()[0], 2),
                "uptime_s": int(float(_read("/proc/uptime").split()[0] or 0)) if _read("/proc/uptime") else None}

    # ── macOS ────────────────────────────────────────────────────────────
    async def _mac_snapshot(self) -> dict[str, Any]:
        ps, vm, memsize, batt, net, boot = await asyncio.gather(
            _run("ps", "-A", "-o", "%cpu="), _run("vm_stat"), _run("sysctl", "-n", "hw.memsize"),
            _run("pmset", "-g", "batt"), _run("netstat", "-ib"), _run("sysctl", "-n", "kern.boottime"))
        return {"cpu": mac_cpu(ps, os.cpu_count() or 1), "mem": mac_memory(vm, memsize), "bat": mac_battery(batt),
                "temp": None, "net": self._mac_network(net), "gpu": None, "load": round(os.getloadavg()[0], 2),
                "uptime_s": mac_uptime(boot, time.time())}

    def _mac_network(self, out: str) -> dict[str, float] | None:
        rx, tx = mac_net_bytes(out)
        now = time.monotonic()
        prev, self._net_prev = self._net_prev, (now, rx, tx)
        if prev is None or now <= prev[0]:
            return None
        dt = now - prev[0]
        return {"down_kbs": round(max(0, rx - prev[1]) / 1024 / dt, 1), "up_kbs": round(max(0, tx - prev[2]) / 1024 / dt, 1)}


async def _run(*argv: str) -> str:
    try:
        proc = await asyncio.create_subprocess_exec(*argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), 2)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return ""
        return out.decode(errors="replace")
    except OSError:
        return ""


def mac_cpu(ps_out: str, cores: int) -> float | None:
    """Sum of every process's %CPU (ps counts one core as 100%), as a share of the whole machine."""
    vals = [float(x) for x in ps_out.split() if re.fullmatch(r"\d+(\.\d+)?", x)]
    return round(min(100.0, sum(vals) / cores), 1) if vals else None


def mac_memory(vm_stat: str, memsize: str) -> dict[str, float] | None:
    """Used = active + wired + compressed pages, like Activity Monitor's "Memory Used"."""
    page = re.search(r"page size of (\d+) bytes", vm_stat)
    total = memsize.strip()
    if not page or not total.isdigit():
        return None
    pages = {k.strip(): int(v) for k, v in re.findall(r'^"?([A-Za-z ]+?)"?:\s+(\d+)\.', vm_stat, re.M)}
    used_pages = pages.get("Pages active", 0) + pages.get("Pages wired down", 0) + pages.get("Pages occupied by compressor", 0)
    used, tot = used_pages * int(page.group(1)) / 2**30, int(total) / 2**30
    return {"used_gb": round(used, 1), "total_gb": round(tot, 1), "pct": round(100 * used / tot, 1)}


def mac_battery(pmset: str) -> dict[str, Any] | None:
    m = re.search(r"(\d+)%;\s*([a-zA-Z ]+);", pmset)
    if not m:
        return None
    state = m.group(2).strip().lower()
    return {"pct": int(m.group(1)), "charging": state in ("charging", "charged", "finishing charge"), "watts": None}


def mac_net_bytes(netstat: str) -> tuple[int, int]:
    """Bytes in/out over the physical interfaces (en*), one row per interface (the <Link#> row)."""
    lines = netstat.splitlines()
    if not lines:
        return 0, 0
    head = lines[0].split()
    try:
        ib, ob = head.index("Ibytes"), head.index("Obytes")
    except ValueError:
        return 0, 0
    rx = tx = 0
    for line in lines[1:]:
        f = line.split()
        if len(f) > max(ib, ob) and f[0].startswith("en") and "<Link#" in line:
            # rows without an address have one column fewer than the header
            shift = len(f) - len(head)
            try:
                rx += int(f[ib + shift])
                tx += int(f[ob + shift])
            except ValueError:
                continue
    return rx, tx


def mac_uptime(boottime: str, now: float) -> int | None:
    m = re.search(r"sec = (\d+)", boottime)
    return int(now - int(m.group(1))) if m else None
