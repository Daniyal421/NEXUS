"""Live resource snapshot for the Diagnostics page and `nexus --status`."""

from __future__ import annotations

import asyncio
import os
import resource
import shutil
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from nexus.app.services import Services


def _rss_mb() -> float:
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024, 1)
    except OSError:
        pass
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)


async def _gpu() -> dict[str, Any] | None:
    if not shutil.which("nvidia-smi"):
        return None
    proc = await asyncio.create_subprocess_exec(
        "nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu", "--format=csv,noheader,nounits",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), 5)
    except TimeoutError:
        proc.kill()
        return None
    parts = [p.strip() for p in out.decode().splitlines()[0].split(",")] if out else []
    if len(parts) < 4:
        return None
    return {"name": parts[0], "vram_used_mb": int(parts[1]), "vram_total_mb": int(parts[2]), "util_percent": int(parts[3])}


async def resource_snapshot(services: "Services") -> dict[str, Any]:
    load1, load5, _ = os.getloadavg()
    loaded: list[dict[str, Any]] = []
    try:
        for m in await services.provider.loaded_models():
            loaded.append({"name": m.name, "size_mb": round(m.size_bytes / 1e6), "vram_mb": round(m.vram_bytes / 1e6), "processor": "GPU" if m.vram_bytes else "CPU"})
    except Exception as exc:
        loaded = [{"name": f"unavailable: {exc}"}]
    db_size = services.config.paths.database.stat().st_size if services.config.paths.database.exists() else 0
    return {
        "process_rss_mb": _rss_mb(),
        "load_average": f"{load1:.2f} / {load5:.2f}",
        "cpu_count": os.cpu_count(),
        "gpu": await _gpu(),
        "loaded_models": loaded,
        "database_mb": round(db_size / 1e6, 2),
        "active_model": services.models.active if services.models else "",
    }
