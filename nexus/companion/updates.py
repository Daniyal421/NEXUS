"""Once a day: is a newer NEXUS on GitHub? It only *tells* you; it never installs anything.

Works when NEXUS runs from a git checkout (the installers clone one). Runs `git fetch` for the
current branch's upstream and compares; nothing else in the checkout is touched.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING

from nexus.core.events import Event

if TYPE_CHECKING:
    from nexus.app.services import Services

log = logging.getLogger("nexus.updates")
REPO = Path(__file__).resolve().parents[2]
DAY = 86400


async def _git(*args: str, timeout: float = 60) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec("git", "-C", str(REPO), *args, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.DEVNULL,
                                                env={"GIT_TERMINAL_PROMPT": "0", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"})
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        return 1, ""
    return proc.returncode or 0, out.decode().strip()


async def check() -> dict | None:
    """{"behind": n, "latest": "subject of the newest commit"} or None (not a checkout, offline, up to date)."""
    if not (REPO / ".git").exists():
        return None
    code, upstream = await _git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if code or "/" not in upstream:
        return None
    remote, branch = upstream.split("/", 1)
    if (await _git("fetch", "--quiet", remote, branch))[0]:
        return None
    code, behind = await _git("rev-list", "--count", "HEAD..@{u}")
    if code or not behind.isdigit() or int(behind) == 0:
        return None
    _, latest = await _git("log", "-1", "--format=%s", "@{u}")
    return {"behind": int(behind), "latest": latest[:120]}


class UpdateChecker:
    def __init__(self, services: "Services") -> None:
        self.s = services
        self.state = Path(services.config.paths.state_dir) / "update_check.json"
        self._task: asyncio.Task | None = None
        self.available: dict | None = None

    async def start(self) -> None:
        self._task = asyncio.create_task(self._loop(), name="update-check")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()

    async def _loop(self) -> None:
        await asyncio.sleep(120)  # not during start-up
        while True:
            try:
                last = json.loads(self.state.read_text()).get("checked", 0)
            except (OSError, ValueError):
                last = 0
            wait = last + DAY - time.time()
            if wait > 0:
                await asyncio.sleep(min(wait, DAY))
                continue
            try:
                found = await check()
            except Exception:
                found = None
                log.debug("update check failed", exc_info=True)
            try:
                self.state.parent.mkdir(parents=True, exist_ok=True)
                self.state.write_text(json.dumps({"checked": time.time(), "found": found}))
            except OSError:
                pass
            if found and found != self.available:
                self.available = found
                n = found["behind"]
                text = f"A NEXUS update is available ({n} change{'s' * (n != 1)}, latest: {found['latest']}). Rerun the installer's update to get it."
                log.info(text)
                if self.s.notifications is not None:
                    await self.s.notifications.notify("NEXUS update available", text, source="updates", speak=False)
                await self.s.bus.publish(Event("nexus.update_available", found, source="updates"))
