"""Clipping: keep the last N seconds of the screen in memory and save them on "clip that".

Uses gpu-screen-recorder's replay buffer (hardware encoding, little CPU). Nothing is written to disk
until you ask for a clip; the buffer only exists while clipping is on, and the panel shows it is.
gpu-screen-recorder is a separate program; NEXUS never installs it by itself.
"""
from __future__ import annotations

import asyncio
import os
import shutil
import signal
import time
from pathlib import Path
from typing import Literal

from pydantic import Field

from nexus.core.events import Event
from nexus.security.policy import Assessment, RiskLevel
from nexus.tools.base import Tool, ToolArgs, ToolResult

CLIP_DIR = Path.home() / "Videos" / "NEXUS clips"


class Clipper:
    def __init__(self) -> None:
        self.proc: asyncio.subprocess.Process | None = None
        self.seconds = 30
        self.started = 0.0

    @property
    def on(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    async def start(self, seconds: int, audio: bool) -> None:
        CLIP_DIR.mkdir(parents=True, exist_ok=True)
        window = "screen" if os.environ.get("XDG_SESSION_TYPE") != "wayland" or os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") else "portal"
        cmd = ["gpu-screen-recorder", "-w", window, "-f", "60", "-c", "mp4", "-r", str(seconds), "-o", str(CLIP_DIR)]
        if audio:
            cmd[1:1] = ["-a", "default_output"]
        self.proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.DEVNULL,
                                                         stderr=asyncio.subprocess.PIPE, start_new_session=True)
        await asyncio.sleep(1.5)
        if self.proc.returncode is not None:
            err = (await self.proc.stderr.read()).decode(errors="replace").strip()[-300:] if self.proc.stderr else ""
            self.proc = None
            raise RuntimeError(err or "gpu-screen-recorder exited")
        self.seconds, self.started = seconds, time.time()

    async def save(self) -> Path | None:
        if not self.on:
            return None
        before = {p.name for p in CLIP_DIR.glob("*.mp4")}
        self.proc.send_signal(signal.SIGUSR1)  # gpu-screen-recorder: save the replay buffer
        for _ in range(40):
            await asyncio.sleep(0.25)
            new = [p for p in CLIP_DIR.glob("*.mp4") if p.name not in before]
            if new:
                return max(new, key=lambda p: p.stat().st_mtime)
        return None

    async def stop(self) -> None:
        if self.on:
            self.proc.send_signal(signal.SIGINT)
            try:
                await asyncio.wait_for(self.proc.wait(), 5)
            except asyncio.TimeoutError:
                self.proc.kill()
        self.proc = None


class Clip(Tool):
    name = "clip"
    description = ("Screen clipping: 'start' keeps the last N seconds of the screen in memory (asks first), 'save' writes "
                   "them to ~/Videos/NEXUS clips ('clip that', 'save the last 30 seconds'), 'stop' ends it, 'status'.")
    category = "media"
    risk = RiskLevel.REVERSIBLE
    timeout = 30.0

    class Args(ToolArgs):
        action: Literal["start", "save", "stop", "status"] = "save"
        seconds: int = Field(30, ge=5, le=300)
        audio: bool = True

    def available(self, s):
        return (shutil.which("gpu-screen-recorder") is not None, "gpu-screen-recorder isn't installed")

    def assess(self, args, s):
        if args.action == "start":
            return Assessment(RiskLevel.SENSITIVE, f"keeps the last {args.seconds} s of your screen"
                                                   + (" and sound" if args.audio else "") + " in memory until you stop it")
        return Assessment(RiskLevel.REVERSIBLE, f"clipping: {args.action}")

    async def run(self, args, ctx):
        s = ctx.services
        c: Clipper = s.extras.setdefault("clipper", Clipper())
        if args.action == "status":
            return ToolResult.success(f"on: keeping the last {c.seconds} s" if c.on else "off")
        if args.action == "stop":
            await c.stop()
            await s.bus.publish(Event("clipping.changed", {"on": False}, source="clip"))
            return ToolResult.success("Clipping off; the buffer is gone")
        if args.action == "start" or not c.on:
            if args.action == "save":
                return ToolResult.failure("clipping isn't on, so there's nothing to save. Say 'start clipping' first.")
            if c.on:
                await c.stop()
            try:
                await c.start(args.seconds, args.audio)
            except (OSError, RuntimeError) as exc:
                return ToolResult.failure(f"couldn't start clipping: {exc}")
            await s.bus.publish(Event("clipping.changed", {"on": True, "seconds": args.seconds}, source="clip"))
            return ToolResult.success(f"Clipping on: say 'clip that' to save the last {args.seconds} s")
        path = await c.save()
        if path is None:
            return ToolResult.failure("the clip didn't appear; is gpu-screen-recorder still running?")
        return ToolResult.success(f"Saved {path.name} in {CLIP_DIR}", {"path": str(path)})
