"""Voice control for songs NEXUS plays in its own browser: queue, skip, similar, now playing."""
from __future__ import annotations

from typing import Literal

from pydantic import Field

from nexus.companion.music import QueuedSong, fmt_time, music_for
from nexus.desktop.browser import BrowserError
from nexus.security.policy import RiskLevel
from nexus.tools.base import Tool, ToolArgs, ToolResult
from nexus.tools.browser import BrowserTool, _fail, _music, _played, watch


_OTHER_PLAYER = {"skip": "next", "pause": "pause", "resume": "play", "stop": "stop"}


async def _other_player(action: str) -> ToolResult:
    """Nothing of NEXUS's own is playing: control whatever media player is (Spotify, a video in Zen…)."""
    import shutil

    from nexus.core import process

    if not shutil.which("playerctl"):
        return ToolResult.failure("Nothing is playing in NEXUS's browser.")
    r = await process.run(["playerctl", _OTHER_PLAYER[action]], timeout=5)
    if not r.ok:
        return ToolResult.failure("Nothing is playing right now.")
    meta = await process.run(["playerctl", "metadata", "--format", "{{playerName}}: {{title}}"], timeout=5)
    what = meta.stdout.strip() if meta.ok else "the player"
    return ToolResult.success({"skip": "Skipped", "pause": "Paused", "resume": "Resumed", "stop": "Stopped"}[action] + f" ({what}).")


class QueueSong(BrowserTool):
    name = "queue_song"
    description = ("Add a song to play after the current one ('queue X', 'play X next', 'X after this'). "
                   "If nothing is playing it just plays it.")
    timeout = 75.0

    class Args(ToolArgs):
        song: str = Field(min_length=1, max_length=200)

    def describe(self, args):
        return f"queue {args.song!r}"

    def available(self, s):
        return _music(s)

    async def run(self, args, ctx):
        from nexus.companion import resolve

        s = ctx.services
        m = music_for(s)
        res, video = await resolve.find_song(s, args.song, loop=False)
        if video is None:
            return ToolResult.failure(f"Couldn't find {res.query!r} on YouTube.")
        try:
            pos, st = await m.add(QueuedSong(video.title, video.url, args.song))
            if pos == 0:
                ok, state, err = await m.play(video.url, video.title, loop=True)
                return _played(state, video.title, res.note()) if ok else ToolResult.failure(err)
        except BrowserError as exc:
            return _fail(exc)
        left = ""
        if st and st.get("duration"):
            remaining = max(0, st["duration"] - st.get("time", 0))
            left = f" It starts when “{st['title']}” ends, in about {fmt_time(remaining)}."
            if remaining > 15 * 60:
                left += " That's a long one, so say 'skip' to go now."
        return ToolResult.success(f"Queued “{video.title}” (number {pos} in the queue).{left}{res.note()}",
                                  {"queue": [q.title for q in m.queue]})


class MusicControl(BrowserTool):
    name = "music"
    description = ("Control the song NEXUS is playing in its browser: skip (next queued song, or a similar one), "
                   "similar ('play something like this': a YouTube mix based on it), pause, resume, stop, "
                   "show_queue, clear_queue. For other apps' players use media_control.")
    timeout = 45.0

    class Args(ToolArgs):
        action: Literal["skip", "similar", "pause", "resume", "stop", "show_queue", "clear_queue"]

    def describe(self, args):
        return f"music: {args.action}"

    def available(self, s):
        return _music(s)

    async def run(self, args, ctx):
        m = music_for(ctx.services)
        try:
            if args.action == "show_queue":
                if not m.queue:
                    return ToolResult.success("The queue is empty.")
                return ToolResult.success(f"{len(m.queue)} queued: " + "; ".join(q.title for q in m.queue),
                                          {"queue": [q.title for q in m.queue]})
            if args.action == "clear_queue":
                return ToolResult.success(f"Cleared {m.clear()} queued song(s).")
            if args.action in _OTHER_PLAYER and not m.queue and await m.state() is None:
                return await _other_player(args.action)
            ok, msg = await getattr(m, args.action)()
        except BrowserError as exc:
            return _fail(exc)
        return ToolResult.success(msg) if ok else ToolResult.failure(msg)


class NowPlaying(Tool):
    name = "now_playing"
    description = "What song or video is playing right now ('what song is this?', 'what's playing?'), and what's queued next."
    category = "browser"
    risk = RiskLevel.READ_ONLY

    async def run(self, args, ctx):
        info = await music_for(ctx.services).now_playing()
        if not info:
            return ToolResult.success("Nothing is playing right now.")
        what = info["title"] + (f" (channel {info['channel']})" if info.get("channel") else "")
        return ToolResult.success(f"{info['status'].capitalize()}: {what}", info)
