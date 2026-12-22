"""NEXUS's music: a queue, skip, "more like this", pause/resume, play for a while.

Songs play through mpv + yt-dlp when both are installed (nexus.companion.mpv): YouTube cuts a
remote-controlled browser off after ~30 s, so that's the only way a song reliably stays on
repeat. Otherwise, and for YouTube mixes ("similar"), they play in a YouTube tab of NEXUS's browser. The queue lives in memory: when the
current video ends, the next queued song starts. "Similar" switches the tab to YouTube's
Mix (radio) for the current song, which keeps going on its own. Nothing here touches the
user's everyday browser or other media players, except reading what's playing.
"""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from nexus.app.services import Services

log = logging.getLogger("nexus.music")

STATE_JS = r"""
() => { const v = document.querySelector('video');
  const t = (document.querySelector('h1.ytd-watch-metadata, h1.title') || {}).innerText || document.title;
  const ch = (document.querySelector('ytd-watch-metadata ytd-channel-name a, #owner ytd-channel-name a') || {}).innerText || '';
  return JSON.stringify({ url: location.href, title: (t || '').trim().replace(/ - YouTube$/, ''), channel: ch.trim(),
    hasVideo: !!v, playing: !!(v && !v.paused && v.readyState > 2), paused: !!(v && v.paused), ended: !!(v && v.ended),
    loop: !!(v && v.loop) || (!!document.documentElement.dataset.nexusRepeat
      && document.documentElement.dataset.nexusRepeat === new URLSearchParams(location.search).get('v')), time: v ? Math.round(v.currentTime) : 0, duration: v && isFinite(v.duration) ? Math.round(v.duration) : 0,
    ad: !!document.querySelector('.ad-showing'),
    error: [...document.querySelectorAll('.ytp-error')].some(e => e.getBoundingClientRect().width > 2) }); }
"""
PAUSE_JS = "() => { const v = document.querySelector('video'); if (!v) return false; v.pause(); return true; }"
RESUME_JS = "() => { const v = document.querySelector('video'); if (!v) return false; v.play(); return true; }"
# both also switch off the repeat keeper (see nexus.tools.browser.LOOP_JS), or it would restart the song
_NO_REPEAT = "delete document.documentElement.dataset.nexusRepeat; const v = document.querySelector('video');"
STOP_JS = "() => { " + _NO_REPEAT + " if (!v) return false; v.pause(); v.loop = false; v.currentTime = 0; return true; }"
NO_LOOP_JS = "() => { " + _NO_REPEAT + " if (!v) return false; v.loop = false; return true; }"
NEXT_BUTTON_JS = r"""
() => { const b = [...document.querySelectorAll('.ytp-next-button')].find(e => e.getBoundingClientRect().width > 2
  && e.getAttribute('aria-disabled') !== 'true'); return b || null; }
"""

# The desktop's media info (MPRIS: the island, playerctl) comes from the page's media session. An ad that
# uBlock cut short can leave its own title there, so set it from the real video. Runs in the page's realm
# because the media session belongs to the page.
MEDIA_SESSION_JS = r"""
(title, artist) => { try { const m = navigator.mediaSession; const cur = (m.metadata && m.metadata.title) || '';
  if (title && cur !== title) m.metadata = new MediaMetadata({ title, artist, album: 'YouTube' });
  return cur; } catch (e) { return 'error: ' + e; } }
"""

_VIDEO_ID = re.compile(r"[?&]v=([\w-]{6,})")


@dataclass(slots=True)
class QueuedSong:
    title: str
    url: str
    asked: str  # what the user said


def video_id(url: str) -> str | None:
    m = _VIDEO_ID.search(url or "")
    return m.group(1) if m else None


def mix_url(vid: str) -> str:
    return f"https://www.youtube.com/watch?v={vid}&list=RD{vid}"


def fmt_time(seconds: int) -> str:
    m, s = divmod(max(0, int(seconds)), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


class Music:
    POLL = 2.0
    GUARD_POLL = 3.0

    def __init__(self, services: "Services") -> None:
        self.s = services
        self.queue: list[QueuedSong] = []
        self._watcher: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self._repeat: str | None = None  # the song NEXUS is keeping on repeat
        self._guard: asyncio.Task[None] | None = None
        from nexus.companion.mpv import Mpv

        self.mpv = Mpv()
        self._timer: asyncio.Task[None] | None = None

    def use_mpv(self) -> bool:
        from nexus.companion import mpv

        cfg = getattr(getattr(self.s, "config", None), "browser", None)
        return getattr(cfg, "music_player", "auto") in ("auto", "mpv") and mpv.available()

    async def play(self, url: str, title: str, *, loop: bool, minutes: float = 0) -> tuple[bool, dict[str, Any], str]:
        """Play a song (mpv if possible, else the browser). `minutes` > 0 stops it after that long."""
        if self._timer and not self._timer.done():
            self._timer.cancel()
        self.stop_repeating()
        if self.use_mpv():
            browser_st = await self._browser_state()
            if browser_st and browser_st.get("playing"):
                await self.browser.call(browser_st["context"], STOP_JS)  # one song at a time
            st = await self.mpv.play(url, title, loop=loop)
            ok, err = True, ""
        else:
            await self.mpv.stop()
            from nexus.tools.browser import watch

            ok, st, err = await watch(self.browser, url, loop=loop)
            if ok and loop:
                self.repeat(url)
        if ok and minutes > 0:
            self._timer = asyncio.create_task(self._stop_after(url, minutes * 60), name="music-timer")
            st["stops_in_minutes"] = minutes
        return ok, st, err

    async def _stop_after(self, url: str, seconds: float) -> None:
        await asyncio.sleep(seconds)
        st = await self.state()
        if st and video_id(st.get("url", "")) == video_id(url):
            log.info("Played %s for the asked %d min; stopping", st.get("title"), seconds // 60)
            await self.stop()

    # ── repeat guard ─────────────────────────────────────────────────────
    # The page's keeper (nexus.tools.browser.LOOP_JS) restarts a song when it ends, but YouTube's player
    # sometimes falls over ("Something went wrong. Refresh or try again later.") at the end of a long
    # video or after a network hiccup, and nothing in the page can bring it back. So while a song is on
    # repeat, NEXUS checks on it and reopens it if it died or ended anyway. Pausing is left alone, and
    # the guard steps aside once another video is opened or repeat is switched off.
    def repeat(self, url: str) -> None:
        self._repeat = url
        if self._guard is None or self._guard.done():
            self._guard = asyncio.create_task(self._keep_repeating(), name="music-repeat")

    def stop_repeating(self) -> None:
        self._repeat = None

    async def _keep_repeating(self) -> None:
        from nexus.tools.browser import watch

        misses = bad = reopened = 0
        while self._repeat:
            await asyncio.sleep(self.GUARD_POLL)
            url = self._repeat
            if not url:
                return
            st = await self.state()
            if st is None:
                misses += 1
                if misses >= 10:  # the tab was closed or left YouTube for ~30 s
                    log.info("Music tab gone; no longer repeating")
                    self._repeat = None
                continue
            misses = 0
            if video_id(st.get("url", "")) != video_id(url):
                self._repeat = None  # something else was opened: that's the user's call
                return
            # an ended song gets a few seconds for the page's keeper to restart it first
            bad = bad + 1 if st.get("error") or st.get("ended") else 0
            if st.get("playing") and st.get("time", 0) > 60:
                reopened = 0
            if bad < (1 if st.get("error") else 2):
                continue
            bad = 0
            if reopened >= 3:
                log.warning("YouTube keeps failing on %s; giving up on repeat", url)
                self._repeat = None
                return
            reopened += 1
            log.info("Repeat: YouTube %s, reopening the song", "showed an error" if st.get("error") else "stopped at the end")
            try:
                await watch(self.browser, url, loop=True)
            except Exception as exc:
                log.warning("Couldn't reopen the repeating song: %s", exc)

    @property
    def browser(self):
        return self.s.browser

    # ── the music tab ────────────────────────────────────────────────────
    async def tab(self):
        """NEXUS's YouTube video tab, or None. Never starts the browser just to look."""
        b = self.browser
        if b is None or not b.connected:
            return None
        try:
            tabs = await b.tabs()
        except Exception:
            return None
        videos = [t for t in tabs if "youtube.com/watch" in t.url]
        if not videos:
            return None
        videos.sort(key=lambda t: not t.active)
        return videos[0]

    async def state(self, tab=None) -> dict[str, Any] | None:
        """What's playing: the mpv song if there is one, else NEXUS's YouTube tab."""
        if tab is None:
            st = await self.mpv.state()
            if st:
                return st
        return await self._browser_state(tab)

    async def _browser_state(self, tab=None) -> dict[str, Any] | None:
        tab = tab or await self.tab()
        if tab is None:
            return None
        try:
            st = await self.browser.call(tab.context, STATE_JS) or {}
        except Exception:
            return None
        st["context"] = tab.context
        return st if st.get("hasVideo") else None

    # ── queue ────────────────────────────────────────────────────────────
    async def add(self, song: QueuedSong) -> tuple[int, dict[str, Any] | None]:
        """Queue a song; returns (position, what's playing now). Position 0 = nothing was
        playing, so the caller should just play it."""
        st = await self.state()
        if not st or st.get("ended") or not (st.get("playing") or st.get("paused")):
            return 0, st
        async with self._lock:
            self.queue.append(song)
            pos = len(self.queue)
        self.stop_repeating()
        if st.get("loop"):
            # a repeating song never "ends", so let this play-through be the last
            if st.get("mpv"):
                await self.mpv.set_loop(False)
            else:
                await self.browser.call(st["context"], NO_LOOP_JS)
        self._ensure_watcher()
        return pos, st

    def clear(self) -> int:
        n = len(self.queue)
        self.queue.clear()
        return n

    def _ensure_watcher(self) -> None:
        if self._watcher is None or self._watcher.done():
            self._watcher = asyncio.create_task(self._watch(), name="music-queue")

    async def _watch(self) -> None:
        misses = 0
        while self.queue:
            await asyncio.sleep(self.POLL)
            st = await self.state()
            if st is None:
                misses += 1
                if misses >= 15:  # the tab was closed or left YouTube for ~30 s: drop the queue
                    log.info("Music tab gone; dropping %d queued song(s)", len(self.queue))
                    self.queue.clear()
                continue
            misses = 0
            if st.get("ended"):
                try:
                    await self.play_next()
                except Exception:
                    log.exception("Couldn't start the next queued song")

    async def play_next(self) -> dict[str, Any] | None:
        async with self._lock:
            if not self.queue:
                return None
            song = self.queue.pop(0)
        # the last queued song repeats, like a normal "play" would
        ok, state, err = await self.play(song.url, song.title, loop=not self.queue)
        if not ok:
            log.warning("Queued song %r didn't start: %s", song.title, err)
            return None
        log.info("Queue: now playing %s", state.get("title") or song.title)
        return {**state, "title": state.get("title") or song.title}

    # ── controls ─────────────────────────────────────────────────────────
    async def skip(self) -> tuple[bool, str]:
        st = await self.state()
        if st is None:
            return False, "Nothing is playing in NEXUS's browser."
        if self.queue:
            nxt = await self.play_next()
            return (True, f"Skipped to “{nxt['title']}”.") if nxt else (False, "The next song didn't start.")
        return await self.similar(st, skipping=True)

    async def similar(self, st: dict[str, Any] | None = None, *, skipping: bool = False) -> tuple[bool, str]:
        """Start YouTube's Mix for the current song and jump to its next track."""
        st = st or await self.state()
        if st is None:
            return False, "Nothing is playing in NEXUS's browser to base it on."
        vid = video_id(st["url"])
        if not vid:
            return False, "Couldn't tell which video is playing."
        self.stop_repeating()
        b = self.browser
        if st.get("mpv"):  # mixes are YouTube's own playlists, so they play in the browser
            await self.mpv.stop()
            from nexus.tools.browser import watch

            await watch(b, mix_url(vid))
            st = await self._browser_state()
            if st is None:
                return False, "YouTube's mix didn't open."
        ctx = st["context"]
        if "list=RD" not in st["url"]:
            await b.navigate(ctx, mix_url(vid))
            for _ in range(20):
                await asyncio.sleep(0.5)
                s2 = await self.state()
                if s2 and "list=RD" in s2["url"]:
                    break
        prev = await self.state() or {}
        before, before_title = prev.get("url", ""), prev.get("title", "")
        node = None
        for _ in range(16):  # the player's next button appears once the playlist loads
            node = await b.call(ctx, NEXT_BUTTON_JS, raw=True)
            if isinstance(node, dict) and "sharedId" in node:
                break
            await asyncio.sleep(0.5)
        if not (isinstance(node, dict) and "sharedId" in node):
            return False, "YouTube didn't offer a next song."
        from nexus.tools.browser import _click

        tab = await self.tab()
        await _click(b, tab, node)
        now = None
        for _ in range(16):
            await asyncio.sleep(0.5)
            now = await self.state()
            # YouTube changes the URL first and the title a moment later
            if now and now.get("url") != before and now.get("playing") and now.get("title") != before_title:
                break
        if now:
            await b.call(ctx, NO_LOOP_JS)  # let the mix move on by itself
            await fix_media_title(b, ctx)
        title = (now or {}).get("title") or "the next song"
        return True, (f"Skipped to “{title}”" if skipping else f"Playing songs like that one, starting with “{title}”") \
            + " (a YouTube mix that keeps going)."

    async def pause(self) -> tuple[bool, str]:
        st = await self.state()
        if st is None:
            return False, "Nothing is playing in NEXUS's browser."
        if st.get("mpv"):
            await self.mpv.pause(True)
            return True, f"Paused “{st['title']}”."
        await self.browser.call(st["context"], PAUSE_JS)
        return True, f"Paused “{st['title']}”."

    async def resume(self) -> tuple[bool, str]:
        st = await self.state()
        if st is None:
            return False, "There's no song in NEXUS's browser to resume."
        if st.get("mpv"):
            await self.mpv.pause(False)
            return True, f"Resumed “{st['title']}”."
        await self.browser.call(st["context"], RESUME_JS)
        await asyncio.sleep(1.0)
        st2 = await self.state()
        if st2 and not st2.get("playing"):
            from nexus.tools.browser import _PLAY_BUTTON_JS, _click

            node = await self.browser.call(st["context"], _PLAY_BUTTON_JS, raw=True)
            if isinstance(node, dict) and "sharedId" in node:
                await _click(self.browser, await self.tab(), node)
        return True, f"Resumed “{st['title']}”."

    async def stop(self) -> tuple[bool, str]:
        self.stop_repeating()
        st = await self.state()
        dropped = self.clear()
        if st is None:
            return (True, f"Cleared {dropped} queued song(s).") if dropped else (False, "Nothing is playing in NEXUS's browser.")
        if self._timer and not self._timer.done() and self._timer is not asyncio.current_task():
            self._timer.cancel()
        if st.get("mpv"):
            await self.mpv.stop()
        else:
            await self.browser.call(st["context"], STOP_JS)
        return True, f"Stopped “{st['title']}”" + (f" and cleared {dropped} queued song(s)." if dropped else ".")

    async def now_playing(self) -> dict[str, Any]:
        """What's playing: NEXUS's own song first, else any other media player."""
        st = await self.state()
        if st:
            info: dict[str, Any] = {"source": "NEXUS (mpv, from YouTube)" if st.get("mpv") else "NEXUS's browser (YouTube)", "title": st["title"], "channel": st.get("channel", ""),
                                    "status": "playing" if st.get("playing") else ("ended" if st.get("ended") else "paused"),
                                    "position": f"{fmt_time(st.get('time', 0))} / {fmt_time(st.get('duration', 0))}",
                                    "repeating": bool(st.get("loop")), "mix": "list=RD" in st.get("url", "")}
            if st.get("ad"):
                info["note"] = "an ad is showing"
            if self.queue:
                info["up_next"] = [q.title for q in self.queue[:5]]
            return info
        from nexus.companion.proactive import now_playing

        other = await now_playing()
        return {"source": "another media player", "title": other, "status": "playing"} if other else {}


async def fix_media_title(b, context: str) -> None:
    """Make the desktop's now-playing show the real song (see MEDIA_SESSION_JS)."""
    try:
        st = await b.call(context, STATE_JS) or {}
        if st.get("title") and not st.get("ad"):
            await b.call(context, MEDIA_SESSION_JS, st["title"], st.get("channel", ""), page_realm=True)
    except Exception as exc:
        log.debug("Couldn't set the media title: %s", exc)


def music_for(services: "Services") -> Music:
    m = services.extras.get("music")
    if m is None:
        m = services.extras["music"] = Music(services)
    return m
