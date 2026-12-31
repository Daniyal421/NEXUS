"""Your homelab by voice or chat: "how's the homelab", "restart Jellyfin", "update Pi-hole".

Talks to the compose project in ``[homelab] dir`` with the docker CLI. Reading (status, the app
addresses, logs) runs freely; restarting or updating an app always asks first.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from nexus.security.policy import Assessment, RiskLevel
from nexus.tools.base import Tool, ToolArgs, ToolResult
from nexus.core import process

# spoken name → compose service
ALIASES = {
    "dashboard": "homepage", "homepage": "homepage", "pihole": "pihole", "pi-hole": "pihole", "pi hole": "pihole",
    "uptime": "uptime-kuma", "uptime kuma": "uptime-kuma", "kuma": "uptime-kuma", "dockge": "dockge",
    "jellyfin": "jellyfin", "sonarr": "sonarr", "radarr": "radarr", "prowlarr": "prowlarr",
    "qbittorrent": "qbittorrent", "torrent": "qbittorrent", "nextcloud": "nextcloud", "syncthing": "syncthing",
    "immich": "immich-server", "photos": "immich-server", "home assistant": "homeassistant",
    "homeassistant": "homeassistant", "hass": "homeassistant",
}
SERVICE_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,62}$")


def homelab_dir(s) -> Path:
    return Path(s.config.homelab.dir).expanduser()


def resolve_app(name: str, services: list[str]) -> str | None:
    q = name.strip().lower().replace("_", " ")
    if not q:
        return None
    target = ALIASES.get(q, q.replace(" ", "-"))
    if target in services:
        return target
    hits = [svc for svc in services if q.replace(" ", "") in svc.replace("-", "")]
    return hits[0] if len(hits) == 1 else None


async def _compose(d: Path, *args: str, timeout: float = 30) -> process.ProcessResult:
    profiles = (d / ".profiles").read_text().split() if (d / ".profiles").is_file() else []
    argv = ["docker", "compose", "--project-directory", str(d)]
    for p in profiles:
        argv += ["--profile", p]
    return await process.run(argv + list(args), timeout=timeout, cwd=d)


async def containers(d: Path) -> list[dict[str, Any]]:
    r = await _compose(d, "ps", "--all", "--format", "json")
    if not r.ok:
        raise RuntimeError(r.stderr.strip().splitlines()[-1] if r.stderr.strip() else "docker compose failed")
    out = r.stdout.strip()
    if not out:
        return []
    if out.startswith("["):
        return json.loads(out)
    return [json.loads(line) for line in out.splitlines() if line.strip()]


class Homelab(Tool):
    name = "homelab"
    description = ("The user's homelab (Docker apps like Pi-hole, Jellyfin, Nextcloud, Immich, Home Assistant): "
                   "status (what's running and healthy), urls (where to open each app), logs of an app, "
                   "restart an app, update an app or all of them (both always ask first).")
    category = "system"
    risk = RiskLevel.READ_ONLY
    keywords = ("homelab", "home lab", "server", "pihole", "pi-hole", "jellyfin", "nextcloud", "immich",
                "home assistant", "container", "docker", "syncthing", "uptime kuma")

    class Args(ToolArgs):
        action: Literal["status", "urls", "logs", "restart", "update"] = "status"
        app: str = Field("", max_length=40, description="the app, e.g. 'jellyfin'; empty = all (update) ")
        lines: int = Field(40, ge=5, le=300)

    def available(self, s):
        d = homelab_dir(s)
        if not shutil.which("docker"):
            return (False, "Docker isn't installed")
        return ((d / "compose.yaml").is_file(), f"no homelab in {d}")

    def assess(self, args, s):
        if args.action in ("restart", "update"):
            what = args.app or "every app"
            return Assessment(RiskLevel.DESTRUCTIVE,
                              f"{args.action}s {what} in your homelab (it's briefly offline"
                              + ("; downloads new images" if args.action == "update" else "") + ")")
        return Assessment(RiskLevel.READ_ONLY, "reads the homelab's status")

    def describe(self, args):
        app = args.app or "the homelab"
        return {"status": "check the homelab", "urls": "list the homelab's addresses", "logs": f"read {app}'s logs",
                "restart": f"restart {app}", "update": f"update {app}"}[args.action]

    async def run(self, args, ctx):
        d = homelab_dir(ctx.services)
        try:
            rows = await containers(d)
        except (RuntimeError, ValueError) as exc:
            return ToolResult.failure(f"Couldn't reach Docker: {exc}")
        names = sorted({r.get("Service", "") for r in rows if r.get("Service")})
        if args.action == "status":
            return self._status(rows)
        if args.action == "urls":
            r = await process.run([str(d / "homelab"), "urls"], timeout=20, cwd=d)
            text = r.stdout.strip()
            return ToolResult.success(text or "Nothing is running yet (./homelab up, then ./homelab serve)")
        app = ""
        if args.app:
            app = resolve_app(args.app, names) or ""
            if not app or not SERVICE_RE.match(app):
                return ToolResult.failure(f"There's no '{args.app}' in the homelab. Apps: {', '.join(names) or 'none'}")
        elif args.action in ("logs", "restart"):
            return ToolResult.failure(f"Which app? {', '.join(names)}")
        if args.action == "logs":
            r = await _compose(d, "logs", "--no-color", "--tail", str(args.lines), app)
            tail = "\n".join(line.split("|", 1)[-1].strip() for line in r.stdout.strip().splitlines()[-args.lines:])
            return ToolResult.success(f"Last {args.lines} lines from {app}:\n{tail or '(empty)'}")
        if args.action == "restart":
            r = await _compose(d, "restart", app, timeout=120)
            return (ToolResult.success(f"{app} restarted") if r.ok
                    else ToolResult.failure(f"Restarting {app} failed: {r.stderr.strip()[-300:]}"))
        target = [app] if app else []
        pull = await _compose(d, "pull", "--quiet", *target, timeout=1800)
        if not pull.ok:
            return ToolResult.failure(f"Downloading the updates failed: {pull.stderr.strip()[-300:]}")
        up = await _compose(d, "up", "-d", *target, timeout=600)
        if not up.ok:
            return ToolResult.failure(f"Restarting after the update failed: {up.stderr.strip()[-300:]}")
        return ToolResult.success(f"Updated {app or 'every app'}; anything with a newer image was restarted.")

    @staticmethod
    def _status(rows: list[dict[str, Any]]) -> ToolResult:
        if not rows:
            return ToolResult.success("The homelab isn't running (./homelab up starts it)")
        bad, ok = [], []
        for r in rows:
            svc, state, health = r.get("Service", "?"), r.get("State", ""), r.get("Health", "")
            if state != "running" or health == "unhealthy":
                bad.append(f"{svc} is {health if health == 'unhealthy' else state or 'stopped'}")
            else:
                ok.append(svc)
        msg = f"{len(ok)} of {len(rows)} homelab apps running"
        msg += (": " + "; ".join(bad)) if bad else ", all healthy."
        return ToolResult.success(msg, {"running": ok, "problems": bad})
