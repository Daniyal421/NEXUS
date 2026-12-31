"""Live system numbers for the HUD's rings: CPU, GPU, memory, battery, temperature, network.

Read only while the HUD is open, from cheap kernel files. The NVIDIA GPU is asked (nvidia-smi)
only when it's already awake: on a laptop, asking a sleeping dGPU would wake it and cost battery.
Works on Linux; elsewhere every field is simply None.
"""
from __future__ import annotations

import asyncio
import glob
import os
import shutil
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

    async def gpu(self) -> dict[str, Any] | None:
        if not self._nv_pci:
            return None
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
        return {"cpu": self.cpu(), "mem": self.memory(), "bat": self.battery(), "temp": self.temperature(),
                "net": self.network(), "gpu": await self.gpu(), "load": round(os.getloadavg()[0], 2),
                "uptime_s": int(float(_read("/proc/uptime").split()[0] or 0)) if _read("/proc/uptime") else None}
