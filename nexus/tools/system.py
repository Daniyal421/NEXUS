"""Read-only system inspection plus volume/media control."""

from __future__ import annotations

import asyncio
import os
import platform
import re
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import Field

from nexus.core import process
from nexus.security.policy import RiskLevel
from nexus.tools.base import Tool, ToolArgs, ToolResult


def _meminfo() -> dict[str, int]:
    out = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        key, _, rest = line.partition(":")
        out[key] = int(rest.split()[0]) * 1024
    return out


def _human(n: int) -> str:
    for unit, scale in (("TB", 1 << 40), ("GB", 1 << 30), ("MB", 1 << 20), ("KB", 1 << 10)):
        if n >= scale:
            return f"{n / scale:.1f} {unit}"
    return f"{n} B"


def _gb(n: float) -> str:
    return f"{n / 1024**3:.1f} GB"


class SystemInfo(Tool):
    name = "get_system_information"
    description = "OS, kernel, CPU, memory, uptime, GPU and battery status."
    category = "system"

    async def run(self, args, ctx):
        mem = _meminfo()
        load = os.getloadavg()
        uptime = float(Path("/proc/uptime").read_text().split()[0])
        os_name = "Linux"
        try:
            for line in Path("/etc/os-release").read_text().splitlines():
                if line.startswith("PRETTY_NAME="):
                    os_name = line.split("=", 1)[1].strip('"')
        except OSError:
            pass
        cpu = platform.processor() or ""
        try:
            m = re.search(r"model name\s*:\s*(.+)", Path("/proc/cpuinfo").read_text())
            cpu = m.group(1) if m else cpu
        except OSError:
            pass
        data = {
            "os": os_name,
            "kernel": platform.release(),
            "cpu": f"{cpu} ({os.cpu_count()} threads)",
            "load_average": [round(x, 2) for x in load],
            "memory": f"{_gb(mem['MemTotal'] - mem['MemAvailable'])} used of {_gb(mem['MemTotal'])}",
            "uptime": f"{int(uptime // 3600)}h {int(uptime % 3600 // 60)}m",
        }
        if shutil.which("nvidia-smi"):
            r = await process.run(["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu", "--format=csv,noheader"], timeout=5)
            if r.ok:
                data["gpu"] = r.stdout.strip()
        for bat in Path("/sys/class/power_supply").glob("BAT*"):
            try:
                data["battery"] = f"{(bat / 'capacity').read_text().strip()}% ({(bat / 'status').read_text().strip()})"
            except OSError:
                pass
        return ToolResult.success(f"{os_name}, {data['memory']}", data)


class Processes(Tool):
    name = "inspect_processes"
    description = "List the top processes by CPU or memory, optionally filtered by name."
    category = "system"

    class Args(ToolArgs):
        sort_by: Literal["cpu", "memory"] = "cpu"
        name_filter: str = ""
        limit: int = Field(15, ge=1, le=60)

    async def run(self, args, ctx):
        key = "-%cpu" if args.sort_by == "cpu" else "-%mem"
        r = await process.run(["ps", "-eo", "pid,%cpu,%mem,etime,comm", f"--sort={key}"], timeout=5)
        rows = []
        for line in r.stdout.splitlines()[1:]:
            parts = line.split(None, 4)
            if len(parts) < 5:
                continue
            if args.name_filter and args.name_filter.casefold() not in parts[4].casefold():
                continue
            rows.append({"pid": int(parts[0]), "cpu%": float(parts[1]), "mem%": float(parts[2]), "elapsed": parts[3], "name": parts[4]})
            if len(rows) >= args.limit:
                break
        return ToolResult.success(f"{len(rows)} processes", rows)


class DiskUsage(Tool):
    name = "inspect_disk_usage"
    description = ("How much disk/storage space is used and free (per drive). With a directory: its size and its "
                   "biggest subfolders. Use for 'how much space do I have left' (no directory) and "
                   "'what's taking up space' (directory, e.g. ~).")
    category = "system"
    timeout = 60.0

    class Args(ToolArgs):
        directory: str | None = Field(None, description="A folder to break down by size (e.g. ~ or ~/Downloads). Omit it to get free/used space per drive.")

    async def run(self, args, ctx):
        if args.directory:
            path = ctx.services.policy.guard.resolve(args.directory)
            # One level deep, same filesystem; unreadable entries are skipped (du still prints the rest).
            r = await process.run(["du", "-x", "-d", "1", "-B1", "--", str(path)], timeout=55)
            sizes = []
            for line in r.stdout.splitlines():
                n, _, name = line.partition("\t")
                if n.isdigit():
                    sizes.append((int(n), name))
            total = next((n for n, name in sizes if name == str(path)), None)
            children = sorted(((n, name) for n, name in sizes if name != str(path)), reverse=True)[:8]
            if total is None:
                return ToolResult.failure(f"Couldn't measure {path}")
            biggest = [{"folder": Path(name).name, "size": _human(n)} for n, name in children if n > 0]
            listing = ", ".join(f"{b['folder']} {b['size']}" for b in biggest[:5])
            return ToolResult.success(f"{path}: {_human(total)} in total" + (f"; biggest: {listing}" if listing else ""),
                                      {"path": str(path), "size": _human(total), "biggest": biggest})
        seen, data = set(), []
        for line in Path("/proc/mounts").read_text().splitlines():
            dev, mnt, fstype = line.split()[:3]
            if not dev.startswith("/dev/") or dev in seen or fstype in ("squashfs",):
                continue
            seen.add(dev)
            mnt = mnt.replace("\\040", " ")
            try:
                u = shutil.disk_usage(mnt)
            except OSError:
                continue
            data.append({"mount": mnt, "device": dev, "used": _gb(u.used), "free": _gb(u.free), "total": _gb(u.total), "percent": round(u.used / u.total * 100)})
        return ToolResult.success(f"{len(data)} filesystems", data)


class NetworkStatus(Tool):
    name = "inspect_network_status"
    description = "Network interfaces, addresses, default route and Wi-Fi connection (local inspection only)."
    category = "system"

    async def run(self, args, ctx):
        data: dict = {}
        r = await process.run(["ip", "-brief", "address"], timeout=5)
        data["interfaces"] = [l for l in r.stdout.splitlines() if not l.startswith("lo ")]
        r = await process.run(["ip", "route", "show", "default"], timeout=5)
        data["default_route"] = r.stdout.strip() or "none"
        if shutil.which("nmcli"):
            r = await process.run(["nmcli", "-t", "-f", "NAME,TYPE,DEVICE", "connection", "show", "--active"], timeout=5)
            data["active_connections"] = r.stdout.splitlines()
        online = data["default_route"] != "none"
        return ToolResult.success("connected" if online else "no default route (offline)", data)


def _cpu_ticks() -> dict[int, tuple[str, int, int]]:
    """pid -> (name, utime+stime ticks, RSS bytes)."""
    out = {}
    page = os.sysconf("SC_PAGE_SIZE")
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            raw = (d / "stat").read_text()
        except OSError:
            continue
        name = raw[raw.find("(") + 1:raw.rfind(")")]
        f = raw[raw.rfind(")") + 2:].split()
        try:
            out[int(d.name)] = (name, int(f[11]) + int(f[12]), int(f[21]) * page)
        except (IndexError, ValueError):
            continue
    return out


async def busiest_process(window: float = 0.6) -> tuple[str, int, int] | None:
    """(name, CPU percent over the last moment, RSS bytes) of the busiest process, not counting NEXUS itself."""
    a = _cpu_ticks()
    await asyncio.sleep(window)
    b = _cpu_ticks()
    hz = os.sysconf("SC_CLK_TCK")
    me = os.getpid()
    best = None
    for pid, (name, ticks, rss) in b.items():
        if pid == me or pid not in a:
            continue
        pct = round((ticks - a[pid][1]) / hz / window * 100)
        if best is None or pct > best[1]:
            best = (name, pct, rss)
    return best


class LaptopHealth(Tool):
    name = "laptop_health"
    description = ("How the laptop is doing right now: CPU and GPU temperature, GPU memory, RAM, battery, disk space "
                   "and the heaviest app ('how's my laptop doing?', 'is it overheating?', 'why is it slow?').")
    category = "system"

    async def run(self, args, ctx):
        from nexus.companion import proactive as pa

        facts: dict = {}
        cpu = pa.cpu_temperature()
        if cpu is not None:
            facts["cpu_temp_c"] = round(cpu)
        gpu = await pa.gpu_status()
        if gpu:
            facts["gpu"] = {"temp_c": gpu["temp"], "memory": f"{gpu['used_mb']}/{gpu['total_mb']} MB ({gpu['percent']}%)",
                            "load_percent": gpu["load"]}
            if gpu["top"]:
                facts["gpu"]["biggest_app"] = f"{gpu['top']} ({gpu['top_mb']} MB)"
        mem = _meminfo()
        if mem:
            used = mem["MemTotal"] - mem["MemAvailable"]
            facts["ram"] = f"{_gb(used)} of {_gb(mem['MemTotal'])} used ({round(used / mem['MemTotal'] * 100)}%)"
        b = pa.battery()
        if b:
            facts["battery"] = f"{b[0]}% ({b[1].lower()})"
        u = shutil.disk_usage(str(Path.home()))
        facts["disk_free"] = f"{_gb(u.free)} free of {_gb(u.total)}"
        busy = await busiest_process()
        if busy:
            facts["busiest_app"] = f"{busy[0]} ({busy[1]}% CPU right now, {_gb(busy[2])} RAM)"
        warn = []
        if facts.get("cpu_temp_c", 0) >= ctx.services.config.proactive.hot_cpu_celsius:
            warn.append("CPU is very hot")
        if gpu and gpu["temp"] >= ctx.services.config.proactive.hot_gpu_celsius:
            warn.append("GPU is very hot")
        if gpu and gpu["percent"] >= ctx.services.config.proactive.vram_warn_percent:
            warn.append("GPU memory is nearly full")
        if warn:
            facts["warnings"] = warn
        bits = []
        if "cpu_temp_c" in facts:
            bits.append(f"CPU {facts['cpu_temp_c']}°C")
        if gpu:
            bits.append(f"GPU {gpu['temp']}°C with {gpu['percent']}% of its memory used")
        if mem:
            bits.append(f"RAM {round(used / mem['MemTotal'] * 100)}% used")
        if b:
            bits.append(f"battery {facts['battery']}")
        bits.append(facts["disk_free"])
        if busy and busy[1] >= 20:
            bits.append(f"busiest app {facts['busiest_app']}")
        head = "Problems: " + "; ".join(warn) + ". " if warn else "Everything looks fine. "
        return ToolResult.success(head + ", ".join(bits) + ".", facts)


class CurrentTime(Tool):
    name = "get_datetime"
    description = "Current local date and time."
    category = "system"

    async def run(self, args, ctx):
        now = datetime.now().astimezone()
        return ToolResult.success(now.strftime("%A %d %B %Y, %H:%M:%S %Z"), {"iso": now.isoformat(), "unix": int(time.time())})


class Volume(Tool):
    name = "set_volume"
    description = "Get or change the output volume: action get | set (percent) | up | down | mute | unmute."
    category = "system"
    risk = RiskLevel.REVERSIBLE

    class Args(ToolArgs):
        action: Literal["get", "set", "up", "down", "mute", "unmute"]
        percent: int | None = Field(None, ge=0, le=150)

    def available(self, s):
        from nexus.platform import IS_MAC

        return (IS_MAC or shutil.which("wpctl") is not None, "wpctl (PipeWire) not installed")

    async def run(self, args, ctx):
        from nexus.platform import IS_MAC

        if IS_MAC:
            return await self._mac(args)
        sink = "@DEFAULT_AUDIO_SINK@"
        cmd = {
            "set": ["wpctl", "set-volume", sink, f"{(args.percent or 50) / 100:.2f}"],
            "up": ["wpctl", "set-volume", "-l", "1.0", sink, f"{(args.percent or 10)}%+"],
            "down": ["wpctl", "set-volume", sink, f"{(args.percent or 10)}%-"],
            "mute": ["wpctl", "set-mute", sink, "1"],
            "unmute": ["wpctl", "set-mute", sink, "0"],
        }.get(args.action)
        if cmd:
            r = await process.run(cmd, timeout=5)
            if not r.ok:
                return ToolResult.failure(r.stderr or "wpctl failed")
        r = await process.run(["wpctl", "get-volume", sink], timeout=5)
        return ToolResult.success(r.stdout.strip())

    async def _mac(self, args):
        step = args.percent or 10
        script = {
            "set": f"set volume output volume {min(100, args.percent if args.percent is not None else 50)}",
            "up": f"set volume output volume (output volume of (get volume settings) + {step})",
            "down": f"set volume output volume (output volume of (get volume settings) - {step})",
            "mute": "set volume output muted true",
            "unmute": "set volume output muted false",
        }.get(args.action)
        if script:
            r = await process.run(["osascript", "-e", script], timeout=5)
            if not r.ok:
                return ToolResult.failure(r.stderr or "couldn't change the volume")
        r = await process.run(["osascript", "-e", "output volume of (get volume settings)"], timeout=5)
        return ToolResult.success(f"Volume: {r.stdout.strip()}%")


class MediaControl(Tool):
    name = "media_control"
    description = "Control media players: play, pause, play-pause, next, previous, status."
    category = "system"
    risk = RiskLevel.REVERSIBLE

    class Args(ToolArgs):
        action: Literal["play", "pause", "play-pause", "next", "previous", "status"]

    def available(self, s):
        return (shutil.which("playerctl") is not None, "playerctl not installed")

    async def run(self, args, ctx):
        if args.action == "status":
            r = await process.run(["playerctl", "metadata", "--format", "{{status}}: {{artist}} — {{title}}"], timeout=5)
        else:
            r = await process.run(["playerctl", args.action], timeout=5)
        return ToolResult.success(r.stdout.strip() or args.action) if r.ok else ToolResult.failure(r.stderr.strip() or "no player")


class Wait(Tool):
    name = "wait"
    description = "Pause for a few seconds (e.g. to let an application finish starting)."
    category = "system"

    class Args(ToolArgs):
        seconds: float = Field(ge=0.1, le=30)

    async def run(self, args, ctx):
        await asyncio.sleep(args.seconds)
        return ToolResult.success(f"Waited {args.seconds}s")
