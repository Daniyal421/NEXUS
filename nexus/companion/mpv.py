"""Songs played through mpv + yt-dlp instead of NEXUS's browser.

YouTube cuts a remote-controlled browser off ~30 s into a video ("Something went wrong") and its
player can fall over at the end of long videos, so a song on repeat kept stopping. mpv streams the
audio itself (yt-dlp finds it), repeats it natively and never shows an ad. NEXUS talks to it over
mpv's JSON control socket, so it keeps working across NEXUS restarts: the mpv process is detached.
"""
from __future__ import annotations

import asyncio
import itertools
import json
import logging
import os
import shutil
from pathlib import Path
from typing import Any

log = logging.getLogger("nexus.music")


def available() -> bool:
    return bool(shutil.which("mpv") and shutil.which("yt-dlp"))


def socket_path() -> Path:
    rt = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/nexus-{os.getuid()}"
    return Path(rt) / "nexus" / "mpv.sock"


class Mpv:
    def __init__(self, sock: Path | None = None) -> None:
        self.sock = sock or socket_path()
        self._ids = itertools.count(1)
        self.url = ""  # what NEXUS last started (mpv only knows the stream URL)

    async def command(self, *args: Any, timeout: float = 3.0) -> Any:
        """Send one command; returns its data, or raises OSError if mpv isn't running."""
        rid = next(self._ids)
        reader, writer = await asyncio.wait_for(asyncio.open_unix_connection(str(self.sock)), timeout)
        try:
            writer.write((json.dumps({"command": list(args), "request_id": rid}) + "\n").encode())
            await writer.drain()
            while True:
                line = await asyncio.wait_for(reader.readline(), timeout)
                if not line:
                    raise OSError("mpv closed the connection")
                msg = json.loads(line)
                if msg.get("request_id") == rid:
                    if msg.get("error") not in ("success", None):
                        raise OSError(f"mpv: {msg.get('error')}")
                    return msg.get("data")
        finally:
            writer.close()

    async def get(self, prop: str) -> Any:
        try:
            return await self.command("get_property", prop)
        except OSError:
            return None

    async def running(self) -> bool:
        try:
            await self.command("get_property", "pid", timeout=1.0)
            return True
        except (OSError, TimeoutError, asyncio.TimeoutError):
            return False

    async def play(self, url: str, title: str, *, loop: bool, wait: float = 12.0) -> dict[str, Any]:
        """Start (or replace) the song. Returns its state once audio is flowing, or after `wait` s."""
        await self.stop()
        self.sock.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        argv = ["mpv", "--no-video", "--no-terminal", "--really-quiet", "--idle=no",
                f"--loop-file={'inf' if loop else 'no'}", f"--input-ipc-server={self.sock}",
                "--keep-open=yes", "--ytdl-format=bestaudio/best", f"--force-media-title={title}", "--audio-client-name=NEXUS",
                "--", url]
        # its own session: it keeps playing if NEXUS restarts, and NEXUS finds it again by the socket
        await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
                                             stderr=asyncio.subprocess.DEVNULL, start_new_session=True)
        self.url = url
        st: dict[str, Any] = {}
        for _ in range(int(wait / 0.5)):
            await asyncio.sleep(0.5)
            st = await self.state() or {}
            if st.get("playing") and st.get("time", 0) > 0:
                break
        return st or {"url": url, "title": title, "playing": False}

    async def state(self) -> dict[str, Any] | None:
        if not await self.running():
            return None
        pos, dur, paused, loop, eof, title = [await self.get(p) for p in
                                              ("time-pos", "duration", "pause", "loop-file", "eof-reached", "media-title")]
        if not self.url:  # NEXUS restarted while mpv kept playing: it still knows the page it was given
            path = await self.get("path")
            self.url = path if isinstance(path, str) and path.startswith("http") else ""
        return {"url": self.url or "", "title": title or "", "channel": "", "hasVideo": True, "context": "mpv", "mpv": True,
                "playing": bool(pos is not None and not paused and not eof), "paused": bool(paused), "ended": bool(eof),
                "loop": loop not in (False, "no", None), "time": int(pos or 0), "duration": int(dur or 0), "ad": False}

    async def set_loop(self, on: bool) -> None:
        try:
            await self.command("set_property", "loop-file", "inf" if on else "no")
        except OSError:
            pass

    async def pause(self, on: bool = True) -> None:
        await self.command("set_property", "pause", on)

    async def stop(self) -> None:
        try:
            await self.command("quit", timeout=2.0)
        except (OSError, TimeoutError, asyncio.TimeoutError):
            pass
        for _ in range(20):  # let it release the socket before a new one starts
            if not await self.running():
                break
            await asyncio.sleep(0.1)
