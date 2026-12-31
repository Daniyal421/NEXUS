"""Browser tools: drive the user's Zen browser (tabs, pages, clicks, typing, email, YouTube).

Risk is judged from what the action would really touch, not from what the
model says: before a click the target element is resolved in the page and
its label checked ("Send", "Buy", "Delete" → level 3, always confirmed), and
the click only happens if the element is still the one that was approved.
Password fields are never typed into.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any, Literal
from urllib.parse import quote, quote_plus, urlencode, urlparse

from pydantic import Field, PrivateAttr

from nexus.desktop.browser import BrowserError, Tab, normalise_url, short_url
from nexus.security.policy import Assessment, PermissionDenied, RiskLevel
from nexus.tools.base import Tool, ToolArgs, ToolResult

# Labels that commit something outside the computer: always confirmed.
COMMIT_WORDS = re.compile(
    r"\b(send|submit|post|publish|tweet|reply|comment|buy|purchase|order|check ?out|pay|payment|place order|"
    r"subscribe|donate|transfer|delete|remove|unsubscribe|confirm|book now|reserve)\b",
    re.IGNORECASE,
)
# Labels that change account state or files: asked unless the user raised auto-approve.
CAUTION_WORDS = re.compile(
    r"\b(download|upload|install|share|sign out|log ?out|save|apply|follow|like|join|accept|allow|archive|mark as)\b",
    re.IGNORECASE,
)
# Pages that show money, credentials or account security.
SENSITIVE_PAGE = re.compile(
    r"bank|paypal|wallet|checkout|payment|billing|password|passkey|2fa|two-factor|authenticator|"
    r"security settings|crypto|bitwarden|1password|lastpass|proton pass|keepass",
    re.IGNORECASE,
)
# Sites where Enter sends a message to other people.
MESSAGING_HOSTS = (
    "mail.google.com", "outlook.live.com", "outlook.office.com", "web.whatsapp.com", "discord.com",
    "messenger.com", "web.telegram.org", "app.slack.com", "x.com", "twitter.com", "linkedin.com",
    "reddit.com", "instagram.com", "facebook.com", "teams.microsoft.com", "chat.google.com",
)


def _host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").removeprefix("www.")
    except ValueError:
        return ""


def _messaging(url: str) -> bool:
    host = _host(url)
    return any(host == h or host.endswith("." + h) for h in MESSAGING_HOSTS)


def _sensitive_page(tab: Tab) -> bool:
    return bool(SENSITIVE_PAGE.search(tab.title) or SENSITIVE_PAGE.search(_host(tab.url)))


def _browser(s) -> tuple[bool, str]:
    if s.browser is None:
        return False, "browser control is disabled in settings"
    if not s.browser.installed():
        return False, f"{s.config.browser.executable} is not installed"
    return True, ""


def _music(s) -> tuple[bool, str]:
    """Songs play through mpv + yt-dlp when they're installed, so they don't need the browser."""
    from nexus.companion.music import music_for

    return (True, "") if music_for(s).use_mpv() else _browser(s)


def _fail(exc: Exception) -> ToolResult:
    return ToolResult.failure(str(exc))


TabRef = Field(None, description="Tab number, or part of its title or site. Omit for the current tab.")


class BrowserTool(Tool):
    category = "browser"
    risk = RiskLevel.REVERSIBLE

    def available(self, s):
        return _browser(s)


class ListTabs(BrowserTool):
    name = "browser_list_tabs"
    description = "List the tabs open in the Zen browser (number, title, site, which is active)."
    risk = RiskLevel.READ_ONLY

    async def run(self, args, ctx):
        try:
            tabs = await ctx.services.browser.tabs()
        except BrowserError as exc:
            return _fail(exc)
        return ToolResult.success(f"{len(tabs)} tabs open", [t.to_dict() for t in tabs])


class SwitchTab(BrowserTool):
    name = "browser_switch_tab"
    description = "Switch to an open browser tab and bring the browser to the front."

    class Args(ToolArgs):
        tab: str = Field(description="Tab number, or part of its title or site, e.g. 'youtube'")

    async def run(self, args, ctx):
        b = ctx.services.browser
        try:
            tab = await b.find_tab(args.tab)
            await b.activate(tab)
        except BrowserError as exc:
            return _fail(exc)
        return ToolResult.success(f"Switched to {tab.title or short_url(tab.url)}")


class CloseTab(BrowserTool):
    name = "browser_close_tab"
    description = "Close a browser tab (Ctrl+Shift+T in Zen reopens it)."

    class Args(ToolArgs):
        tab: str | None = TabRef

    async def run(self, args, ctx):
        b = ctx.services.browser
        try:
            tab = await b.find_tab(args.tab)
            await b.close_tab(tab)
            await asyncio.sleep(0.3)
            still = any(t.context == tab.context for t in await b.tabs())
        except BrowserError as exc:
            return _fail(exc)
        if still:
            return ToolResult.failure(f"Asked to close {tab.title}, but it is still open (the page may be asking to confirm leaving).")
        return ToolResult.success(f"Closed {tab.title or short_url(tab.url)}")


class ReadPage(BrowserTool):
    name = "browser_read_page"
    description = (
        "Read the current (or given) browser tab: its text and a numbered list of the links, buttons and fields "
        "visible on screen. Use before clicking or typing on a page, and to summarise or answer questions about it."
    )
    risk = RiskLevel.READ_ONLY
    timeout = 40.0

    class Args(ToolArgs):
        tab: str | None = TabRef
        include_text: bool = Field(True, description="Include the page text (false = only the elements, faster)")
        _checked: bool = PrivateAttr(False)

    async def refine(self, args, s, assessment):
        tab = await s.browser.find_tab(args.tab)
        args._checked = True
        if _sensitive_page(tab):
            return Assessment(RiskLevel.DESTRUCTIVE, f"reads '{tab.title or _host(tab.url)}', which may show passwords or financial details")
        return assessment

    async def run(self, args, ctx):
        b = ctx.services.browser
        try:
            tab = await b.find_tab(args.tab)
            if not args._checked and _sensitive_page(tab):
                return ToolResult.failure("That page may show passwords or financial details and couldn't be checked first; not read.")
            snap = await b.snapshot(tab, max_text=ctx.services.config.browser.max_page_chars if args.include_text else 0)
        except BrowserError as exc:
            return _fail(exc)
        data: dict[str, Any] = {"title": snap["title"], "site": short_url(snap["url"]), "elements": snap["elements"]}
        if args.include_text:
            data["text"] = snap["text"] + (" …[more below; scroll to read further]" if snap.get("truncated") else "")
        if snap.get("scroll", {}).get("max"):
            data["scroll"] = f"{snap['scroll']['y']} of {snap['scroll']['max']} px"
        if snap.get("focused"):
            data["focused_field"] = snap["focused"]
        return ToolResult.success(f"Read {snap['title'] or short_url(snap['url'])}: {len(snap['elements'])} elements", data)

    def describe(self, args):
        return f"read browser tab {args.tab or '(current)'}"


class ClickArgs(ToolArgs):
    element: str = Field(min_length=1, max_length=120, description="Element number from browser_read_page, or its visible text, e.g. '3' or 'Sign in'")
    tab: str | None = TabRef
    double: bool = False
    _seen: dict[str, Any] | None = PrivateAttr(None)


class Click(BrowserTool):
    name = "browser_click"
    description = "Click a link, button or other element on the current browser page (by number from browser_read_page, or by its text)."
    Args = ClickArgs
    timeout = 30.0

    def assess(self, args, s):
        if not args.element.strip().isdigit() and COMMIT_WORDS.search(args.element):
            return Assessment(RiskLevel.DESTRUCTIVE, f"clicks '{args.element}', which may send, buy, post or delete something")
        return Assessment(self.risk)

    async def refine(self, args, s, assessment):
        b = s.browser
        tab = await b.find_tab(args.tab)
        info = await b.resolve(tab, args.element)
        args._seen = {"context": tab.context, "index": info["index"], "label": info["label"]}
        where = _host(tab.url) or "this page"
        label = info["label"] or info["tag"]
        if COMMIT_WORDS.search(label):
            return Assessment(RiskLevel.DESTRUCTIVE, f"clicks “{label}” on {where} — this may send, buy, post or delete something")
        if CAUTION_WORDS.search(label) or info.get("submit"):
            return Assessment(RiskLevel.SENSITIVE, f"clicks “{label}” on {where}")
        if _sensitive_page(tab):
            return Assessment(RiskLevel.SENSITIVE, f"clicks “{label}” on a payment or account-security page")
        return Assessment(assessment.level, f"clicks “{label}” on {where}")

    async def run(self, args, ctx):
        b = ctx.services.browser
        seen = args._seen
        if seen is None:
            return ToolResult.failure("Couldn't check what that element is, so nothing was clicked. Read the page and try again.")
        try:
            tab = await b.find_tab(args.tab)
            info = await b.resolve(tab, str(seen["index"]))
            if tab.context != seen["context"] or info["label"] != seen["label"]:
                return ToolResult.failure("The page changed before the click; nothing was clicked. Read the page again.")
            if info.get("disabled"):
                return ToolResult.failure(f"“{info['label']}” is disabled on the page.")
            before = tab.url
            await b.click(tab, info["index"], double=args.double)
            await asyncio.sleep(0.8)
            await b.wait_ready(tab, timeout=6)
            after = (await b.refresh(tab)).url
        except BrowserError as exc:
            return _fail(exc)
        moved = f"; now on {short_url(after)}" if after != before else ""
        return ToolResult.success(f"Clicked “{info['label'] or info['tag']}”{moved}. Read the page again to see the result.")


class TypeArgs(ToolArgs):
    element: str = Field(min_length=1, max_length=120, description="Field number from browser_read_page, or its label/placeholder, e.g. 'Search'")
    text: str = Field(min_length=1, max_length=5000)
    submit: bool = Field(False, description="Press Enter afterwards (e.g. to search)")
    clear: bool = Field(True, description="Replace what is already in the field")
    tab: str | None = TabRef
    _seen: dict[str, Any] | None = PrivateAttr(None)


class TypeIntoPage(BrowserTool):
    name = "browser_type"
    description = "Type text into a field on the current browser page (search boxes, forms, message boxes); optionally press Enter."
    Args = TypeArgs
    timeout = 60.0

    async def refine(self, args, s, assessment):
        b = s.browser
        tab = await b.find_tab(args.tab)
        info = await b.resolve(tab, args.element)
        if info.get("password"):
            raise PermissionDenied("NEXUS never types into password fields; the user has to enter passwords themselves")
        if not info.get("editable"):
            raise PermissionDenied(f"“{info['label'] or info['tag']}” is not a text field")
        args._seen = {"context": tab.context, "index": info["index"], "label": info["label"], "multiline": info.get("multiline", False)}
        where = _host(tab.url) or "this page"
        if args.submit:
            if _messaging(tab.url):
                return Assessment(RiskLevel.DESTRUCTIVE, f"types and presses Enter on {where} — this may send a message")
            if not info.get("searchy"):
                return Assessment(RiskLevel.SENSITIVE, f"types into “{info['label']}” and submits it on {where}")
        if _sensitive_page(tab):
            return Assessment(RiskLevel.SENSITIVE, f"types on a payment or account-security page ({where})")
        return Assessment(assessment.level, f"types into “{info['label'] or 'a field'}” on {where}")

    async def run(self, args, ctx):
        b = ctx.services.browser
        seen = args._seen
        if seen is None:
            return ToolResult.failure("Couldn't check that field, so nothing was typed. Read the page and try again.")
        try:
            tab = await b.find_tab(args.tab)
            info = await b.resolve(tab, str(seen["index"]))
            if tab.context != seen["context"] or info["label"] != seen["label"] or info.get("password"):
                return ToolResult.failure("The page changed before typing; nothing was typed. Read the page again.")
            await b.type_into(tab, info["index"], args.text, clear=args.clear, multiline=bool(seen["multiline"]))
            if args.submit:
                await b.press(tab, "enter")
                await asyncio.sleep(0.8)
                await b.wait_ready(tab, timeout=6)
        except BrowserError as exc:
            return _fail(exc)
        return ToolResult.success(f"Typed into “{info['label'] or 'the field'}”" + (" and pressed Enter" if args.submit else ""))

    def describe(self, args):
        preview = args.text if len(args.text) <= 60 else args.text[:57] + "…"
        return f"type {preview!r} into {args.element!r}" + (" and press Enter" if args.submit else "")


class PressKeyArgs(ToolArgs):
    key: str = Field(description="enter, tab, escape, backspace, up, down, left, right, pageup, pagedown, home, end, space, or one character")
    modifiers: list[Literal["ctrl", "shift", "alt"]] = Field(default_factory=list)
    tab: str | None = TabRef


class PressKey(BrowserTool):
    name = "browser_press_key"
    description = "Press a key (optionally with ctrl/shift/alt) in the current browser page, e.g. Escape to close a popup or k to pause YouTube."
    Args = PressKeyArgs

    def assess(self, args, s):
        if args.key.casefold() in ("enter", "return"):
            return Assessment(RiskLevel.SENSITIVE, "presses Enter (may submit or send)")
        return Assessment(self.risk)

    async def refine(self, args, s, assessment):
        if args.key.casefold() not in ("enter", "return"):
            return assessment
        b = s.browser
        tab = await b.find_tab(args.tab)
        field = await b.focused_field(tab)
        if field.get("password"):
            return Assessment(RiskLevel.SENSITIVE, "presses Enter in a password field (signs in)")
        if _messaging(tab.url):
            return Assessment(RiskLevel.DESTRUCTIVE, f"presses Enter on {_host(tab.url)} — this may send a message")
        if field.get("searchy"):
            return Assessment(RiskLevel.REVERSIBLE, "presses Enter in a search box")
        return Assessment(RiskLevel.SENSITIVE, f"presses Enter on {_host(tab.url) or 'the page'} (may submit a form)")

    async def run(self, args, ctx):
        b = ctx.services.browser
        try:
            tab = await b.find_tab(args.tab)
            await b.press(tab, args.key, list(args.modifiers))
        except BrowserError as exc:
            return _fail(exc)
        return ToolResult.success(f"Pressed {'+'.join([*args.modifiers, args.key])}")


class Scroll(BrowserTool):
    name = "browser_scroll"
    description = "Scroll the current browser page up, down, to the top or to the bottom."

    class Args(ToolArgs):
        direction: Literal["down", "up", "top", "bottom"] = "down"
        tab: str | None = TabRef

    async def run(self, args, ctx):
        b = ctx.services.browser
        try:
            tab = await b.find_tab(args.tab)
            pos = await b.scroll(tab, args.direction)
        except BrowserError as exc:
            return _fail(exc)
        at_end = pos.get("y", 0) >= pos.get("max", 0) - 2
        return ToolResult.success(f"Scrolled {args.direction}" + (" (at the bottom)" if at_end and args.direction != "up" else ""))


class History(BrowserTool):
    name = "browser_navigate"
    description = "Go back, forward or reload in a browser tab."

    class Args(ToolArgs):
        action: Literal["back", "forward", "reload"]
        tab: str | None = TabRef

    async def run(self, args, ctx):
        b = ctx.services.browser
        try:
            tab = await b.find_tab(args.tab)
            if args.action == "reload":
                await b.reload(tab)
            else:
                await b.traverse(tab, -1 if args.action == "back" else 1)
                await asyncio.sleep(0.6)
                await b.wait_ready(tab)
            now = await b.refresh(tab)
        except BrowserError as exc:
            return _fail(exc)
        return ToolResult.success(f"{args.action.capitalize()}: now on {now.title or short_url(now.url)}")


SITE_SEARCH = {
    "youtube": "https://www.youtube.com/results?search_query={q}",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search={q}",
    "github": "https://github.com/search?q={q}",
    "reddit": "https://www.reddit.com/search/?q={q}",
    "maps": "https://www.google.com/maps/search/{q}",
    "images": "https://www.google.com/search?tbm=isch&q={q}",
    "amazon": "https://www.amazon.com/s?k={q}",
}


class BrowserSearch(BrowserTool):
    name = "browser_search"
    description = "Search the web in the Zen browser and show the results (optionally on a site: youtube, wikipedia, github, reddit, maps, images, amazon)."

    class Args(ToolArgs):
        query: str = Field(min_length=1, max_length=300)
        site: Literal["web", "youtube", "wikipedia", "github", "reddit", "maps", "images", "amazon"] = "web"
        new_tab: bool = True

    async def run(self, args, ctx):
        from nexus.companion import resolve

        b = ctx.services.browser
        res = await resolve.understand(ctx.services, args.query, site="youtube" if args.site == "youtube" else "web")
        query = res.query
        if args.site == "web":
            url = ctx.services.config.browser.search_url.replace("{query}", quote_plus(query))
        else:
            url = SITE_SEARCH[args.site].replace("{q}", quote_plus(query) if args.site != "maps" else quote(query))
        try:
            tab = await b.open(url, new_tab=args.new_tab)
        except BrowserError as exc:
            return _fail(exc)
        site = "Google" if args.site == "web" and "google." in url else args.site.capitalize()
        return ToolResult.success(f"Searched {site} for {query!r}{res.note()}; results are open in tab {tab.number}. "
                                  "Use browser_read_page to see them.")


_FIRST_VIDEO_JS = r"""
() => {
  const links = [...document.querySelectorAll('ytd-video-renderer a#video-title, ytd-rich-item-renderer a#video-title-link, a#video-title')];
  for (const a of links) {
    const href = a.href || '';
    if (!href.includes('/watch?v=')) continue;
    if (a.closest('ytd-ad-slot-renderer, ytd-promoted-video-renderer, [is-ad]')) continue;
    const r = a.getBoundingClientRect(); if (r.width < 2) continue;
    a.scrollIntoView({ block: 'center' });
    return a;
  }
  return null;
}
"""

_PLAYER_JS = r"""
() => { const v = document.querySelector('video'); const t = (document.querySelector('h1.ytd-watch-metadata, h1.title') || {}).innerText || document.title;
  return JSON.stringify({ url: location.href, title: (t || '').trim().replace(/ - YouTube$/, ''), playing: !!(v && !v.paused && v.readyState > 2), hasVideo: !!v }); }
"""


_PLAY_BUTTON_JS = r"""
() => { const vis = e => e && e.getBoundingClientRect().width > 2;
  const b = [...document.querySelectorAll('.ytp-large-play-button, .ytp-play-button, #movie_player')].find(vis);
  if (b) b.scrollIntoView({block: 'center'}); return b || null; }
"""

# Repeat the open video. The <video> element's own loop flag isn't reliable on YouTube: it's lost when YouTube
# swaps the media in (after an ad, or a slow first load), and on a long video the jump back to 0:00 stalls
# because YouTube has dropped the start from its buffer, so the song plays once and stops. Instead a small
# keeper watches YouTube's player and, when the video ends, seeks back with YouTube's own controls (which
# refetch properly) before autoplay can move on. It runs in the page because those controls live there.
# It stops by itself once another video is opened, and STOP_JS/NO_LOOP_JS (nexus.companion.music) switch it
# off by removing the data-nexus-repeat marker, which both NEXUS's sandbox and the page can see.
LOOP_JS = r"""
(on) => { const root = document.documentElement; const vid = () => new URLSearchParams(location.search).get('v');
  const v = document.querySelector('video'); if (v) v.loop = false;
  if (!on) { delete root.dataset.nexusRepeat; return false; }
  const id = vid(); if (!id) return false;
  root.dataset.nexusRepeat = id;
  if (window.__nexusRepeat) return true;
  let stuck = 0;
  const restart = () => { const p = document.getElementById('movie_player');
    if (p && p.seekTo) { p.seekTo(0, true); p.playVideo(); } else { const v = document.querySelector('video'); if (v) { v.currentTime = 0; v.play(); } } };
  const keep = () => {
    if (!root.dataset.nexusRepeat || root.dataset.nexusRepeat !== vid()) {
      clearInterval(window.__nexusRepeat); window.__nexusRepeat = 0; delete root.dataset.nexusRepeat; return; }
    const p = document.getElementById('movie_player'); const v = document.querySelector('video');
    if (!v || document.querySelector('.ad-showing')) return;
    const state = p && p.getPlayerState ? p.getPlayerState() : -1;
    const atEnd = isFinite(v.duration) && v.duration > 0 && v.currentTime >= v.duration - 0.5;
    stuck = atEnd && (v.paused || state === 3) ? stuck + 1 : 0;
    if (state === 0 || v.ended || stuck >= 6) { stuck = 0; restart(); } };
  window.__nexusRepeat = setInterval(keep, 500); return true; }
"""


async def _click(b, tab, node) -> None:
    """A real click (not a script) counts as a user gesture, so autoplay is allowed."""
    await b.command("input.performActions", {"context": tab.context, "actions": [{"type": "pointer", "id": "nexus-mouse", "parameters": {"pointerType": "mouse"}, "actions": [
        {"type": "pointerMove", "x": 0, "y": 0, "origin": {"type": "element", "element": {"sharedId": node["sharedId"]}}},
        {"type": "pointerDown", "button": 0}, {"type": "pointerUp", "button": 0}]}]})
    await b.command("input.releaseActions", {"context": tab.context})


async def _youtube_tab(b, url: str):
    """Reuse the current YouTube tab if that's what's in front, else open a new one."""
    await b.ensure()
    current = await b.find_tab(None)
    if "youtube.com" in _host(current.url):
        await b.navigate(current.context, url)
        await b.activate(current)
        return current
    return await b.open(url)


async def _wait_playing(b, tab, seconds: float) -> dict[str, Any]:
    state: dict[str, Any] = {}
    for _ in range(int(seconds / 0.5)):
        await asyncio.sleep(0.5)
        state = await b.call(tab.context, _PLAYER_JS) or {}
        if state.get("playing"):
            break
    return state


async def watch(b, url: str, *, loop: bool = False) -> tuple[bool, dict[str, Any], str]:
    """Open a YouTube video and make sure it plays (and loops if asked).
    Returns (ok, player state, error)."""
    tab = await _youtube_tab(b, url)
    if "consent." in _host((await b.refresh(tab)).url):
        return False, {}, "YouTube is showing a cookie-consent page; accept or reject it in Zen first."
    state = await _wait_playing(b, tab, 2.5)
    if not state.get("playing") and state.get("hasVideo"):
        node = await b.call(tab.context, _PLAY_BUTTON_JS, raw=True)  # autoplay was blocked: press play like a person
        if isinstance(node, dict) and "sharedId" in node:
            await _click(b, tab, node)
            state = await _wait_playing(b, tab, 5)
    if loop:
        state["looping"] = bool(await b.call(tab.context, LOOP_JS, True, page_realm=True))
    if state.get("playing"):
        from nexus.companion.music import fix_media_title

        await fix_media_title(b, tab.context)
    return True, state, ""


async def _click_first_result(b, query: str) -> dict[str, Any] | ToolResult:
    """Fallback when YouTube's results page couldn't be read directly: click the first video."""
    tab = await _youtube_tab(b, SITE_SEARCH["youtube"].replace("{q}", quote_plus(query)))
    if "consent." in _host((await b.refresh(tab)).url):
        return ToolResult.failure("YouTube is showing a cookie-consent page; accept or reject it in Zen first.")
    node = None
    for _ in range(40):  # results render asynchronously
        node = await b.call(tab.context, _FIRST_VIDEO_JS, raw=True)
        if isinstance(node, dict) and node.get("type") == "node":
            break
        await asyncio.sleep(0.25)
    if not isinstance(node, dict) or "sharedId" not in node:
        return ToolResult.failure(f"Opened YouTube results for {query!r}, but couldn't find a video to play.")
    await asyncio.sleep(0.2)
    await _click(b, tab, node)
    return await _wait_playing(b, tab, 12)


def _played(state: dict[str, Any], what: str, note: str = "") -> ToolResult:
    if "/watch" not in state.get("url", ""):
        return ToolResult.failure("YouTube didn't open the video.")
    title = state.get("title") or what
    loop = " on loop" if state.get("looping") else ""
    if state.get("playing"):
        return ToolResult.success(f"Playing “{title}” on YouTube{loop}{note}")
    return ToolResult.success(f"Opened “{title}”{loop}, it should start in a few seconds (YouTube is still loading it){note}")


class PlayYouTube(BrowserTool):
    name = "play_youtube"
    description = ("Find a video on YouTube and play it, e.g. 'how to cook rice' or 'Linus Torvalds interview'. "
                   "For songs and music use play_song instead.")
    timeout = 60.0

    class Args(ToolArgs):
        query: str = Field(min_length=1, max_length=200)

    async def run(self, args, ctx):
        from nexus.companion import resolve

        b = ctx.services.browser
        res, video = await resolve.find_video(ctx.services, args.query)
        try:
            if video is None:
                state = await _click_first_result(b, res.query)
                if isinstance(state, ToolResult):
                    return state
                return _played(state, res.query, res.note())
            ok, state, err = await watch(b, video.url)
        except BrowserError as exc:
            return _fail(exc)
        return _played(state, video.title, res.note()) if ok else ToolResult.failure(err)


class PlaySong(BrowserTool):
    name = "play_song"
    description = ("Play a song or a game/film soundtrack on YouTube, by default a long looped version "
                   "(e.g. 'Megalovania', 'Blinding Lights by The Weeknd'). Fixes misheard names.")
    timeout = 75.0

    class Args(ToolArgs):
        song: str = Field(min_length=1, max_length=200)
        loop: bool = Field(True, description="prefer a looped/extended version and repeat it")
        minutes: float = Field(0, ge=0, le=24 * 60, description="stop after this many minutes ('for 2 hours' = 120); 0 = until stopped")

    def describe(self, args):
        return f"play {args.song!r} on YouTube" + (" (looped)" if args.loop else "")

    def available(self, s):
        return _music(s)

    async def run(self, args, ctx):
        from nexus.companion import resolve

        from nexus.companion.music import music_for

        b = ctx.services.browser
        if music_for(ctx.services).queue:
            args = args.model_copy(update={"loop": False})  # songs are queued after this one, so let it end
        res, video = await resolve.find_song(ctx.services, args.song, loop=args.loop)
        try:
            if video is None:
                if not _browser(ctx.services)[0]:
                    return ToolResult.failure(f"Couldn't find {res.query!r} on YouTube.")
                state = await _click_first_result(b, res.query + (" loop" if args.loop else ""))
                if isinstance(state, ToolResult):
                    return state
                return _played(state, res.query, res.note())
            # even a 1-hour loop video ends after its hour, so it's repeated too
            ok, state, err = await music_for(ctx.services).play(video.url, video.title, loop=args.loop, minutes=args.minutes)
        except BrowserError as exc:
            return _fail(exc)
        if ok and args.minutes:
            m = int(args.minutes)
            note = f" for {m // 60} h{f' {m % 60} min' if m % 60 else ''}" if m >= 60 else f" for {m} min"
            return _played(state, video.title, note + res.note())
        return _played(state, video.title, res.note()) if ok else ToolResult.failure(err)


# ── email ────────────────────────────────────────────────────────────────

EMAIL = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$")


def _addresses(raw: str) -> list[str]:
    return [a.strip() for a in re.split(r"[,;]", raw or "") if a.strip()]


_GMAIL_COMPOSE_JS = r"""
() => {
  const sends = [...document.querySelectorAll('div[role=button][data-tooltip^="Send"], div[role=button][aria-label^="Send"]')]
    .filter(b => { const r = b.getBoundingClientRect(); return r.width > 2 && r.height > 2; });
  const dialog = sends.length ? (sends[0].closest('[role=dialog], form, .M9') || document) : document;
  const subject = (dialog.querySelector('input[name=subjectbox]') || {}).value || '';
  const to = [...dialog.querySelectorAll('[email], [data-hovercard-id*="@"]')].map(e => e.getAttribute('email') || e.getAttribute('data-hovercard-id')).filter(Boolean);
  const body = ((dialog.querySelector('div[aria-label="Message Body"], div[role=textbox][contenteditable=true]') || {}).innerText || '').trim();
  return JSON.stringify({ composers: sends.length, subject, to: [...new Set(to)].slice(0, 10), body_chars: body.length, signin: location.host.startsWith('accounts.') });
}
"""

_GMAIL_SEND_BUTTON_JS = r"""
() => { const b = [...document.querySelectorAll('div[role=button][data-tooltip^="Send"], div[role=button][aria-label^="Send"]')].find(b => b.getBoundingClientRect().width > 2); if (b) b.scrollIntoView({block: 'center'}); return b || null; }
"""


class DraftEmail(BrowserTool):
    name = "draft_email"
    description = (
        "Write an email and open it, ready to review, in a compose window (Gmail in Zen by default). "
        "Write the complete email yourself: subject, greeting, body and sign-off. Does NOT send it."
    )
    timeout = 45.0

    class Args(ToolArgs):
        to: str = Field("", max_length=500, description="Recipient address(es), comma-separated; empty if unknown")
        subject: str = Field(max_length=200)
        body: str = Field(min_length=1, max_length=6000)
        cc: str = Field("", max_length=500)

    def available(self, s):
        if s.config.browser.email_service == "mailto":
            import shutil

            return (_opener() is not None, "xdg-open not installed")
        return _browser(s)

    def assess(self, args, s):
        for addr in _addresses(args.to) + _addresses(args.cc):
            if not EMAIL.match(addr):
                raise PermissionDenied(f"{addr!r} is not an email address; leave 'to' empty and let the user fill it in")
        return Assessment(self.risk, "opens a draft email (nothing is sent)")

    def _url(self, args, service: str) -> str:
        if service == "outlook":
            q = {"to": args.to, "subject": args.subject, "body": args.body}
            if args.cc:
                q["cc"] = args.cc
            return "https://outlook.live.com/mail/0/deeplink/compose?" + urlencode(q, quote_via=quote)
        if service == "mailto":
            q = {"subject": args.subject, "body": args.body}
            if args.cc:
                q["cc"] = args.cc
            return f"mailto:{quote(args.to, safe='@,')}?" + urlencode(q, quote_via=quote)
        q = {"view": "cm", "fs": "1", "tf": "1", "to": args.to, "su": args.subject, "body": args.body}
        if args.cc:
            q["cc"] = args.cc
        return "https://mail.google.com/mail/?" + urlencode(q, quote_via=quote)

    async def run(self, args, ctx):
        s = ctx.services
        service = s.config.browser.email_service
        url = self._url(args, service)
        if service == "mailto":
            from nexus.core import process

            process.spawn_detached([_opener(), url])
            return ToolResult.success("Opened the draft in your mail app; nothing has been sent.")
        b = s.browser
        try:
            tab = await b.open(url)
            if service != "gmail":
                return ToolResult.success(f"Draft open in {service} (tab {tab.number}); nothing has been sent.")
            state: dict[str, Any] = {}
            for _ in range(30):  # Gmail renders the composer asynchronously
                await asyncio.sleep(0.5)
                state = await b.call(tab.context, _GMAIL_COMPOSE_JS) or {}
                if state.get("composers") or state.get("signin"):
                    break
        except BrowserError as exc:
            return _fail(exc)
        if state.get("signin"):
            return ToolResult.failure("Gmail wants you to sign in first; the draft will open after you do.")
        if not state.get("composers"):
            return ToolResult.success(f"Opened Gmail compose in tab {tab.number}, but couldn't confirm the draft appeared yet.")
        return ToolResult.success(
            f"Draft ready in Gmail (tab {tab.number}) to {', '.join(state.get('to') or ['(no recipient yet)'])}, subject “{state.get('subject')}”. Not sent.",
        )

    def describe(self, args):
        return f"draft an email to {args.to or '(recipient not set)'}: {args.subject!r}"


class SendEmail(BrowserTool):
    name = "send_email"
    sends_out = True
    description = "Send the email draft currently open in Gmail. Only when the user explicitly asks to send it; they will be asked to confirm."
    risk = RiskLevel.DESTRUCTIVE
    timeout = 40.0

    class Args(ToolArgs):
        tab: str | None = Field(None, description="Tab with the draft; omit to find it automatically")
        _seen: dict[str, Any] | None = PrivateAttr(None)

    def available(self, s):
        if s.config.browser.email_service != "gmail":
            return False, "sending is only automated for Gmail; send from your mail app"
        return _browser(s)

    async def _find(self, b, ref):
        if ref:
            tabs = [await b.find_tab(ref)]
        else:
            tabs = [t for t in await b.tabs() if _host(t.url) == "mail.google.com"]
        found = []
        for t in tabs:
            info = await b.call(t.context, _GMAIL_COMPOSE_JS)
            if isinstance(info, dict) and info.get("composers"):
                found.append((t, info))
        return found

    async def refine(self, args, s, assessment):
        found = await self._find(s.browser, args.tab)
        if len(found) != 1:
            return assessment  # run() explains
        tab, info = found[0]
        if info["composers"] != 1:
            return assessment
        args._seen = {"context": tab.context, "subject": info["subject"], "to": info["to"]}
        return Assessment(RiskLevel.DESTRUCTIVE, f"sends the email “{info['subject'] or '(no subject)'}” to {', '.join(info['to']) or '(no recipient)'} from your Gmail")

    async def run(self, args, ctx):
        b = ctx.services.browser
        try:
            found = await self._find(b, args.tab)
            if not found:
                return ToolResult.failure("There's no Gmail draft open to send.")
            if len(found) > 1 or found[0][1]["composers"] != 1:
                return ToolResult.failure("More than one Gmail draft is open; say which tab to send.")
            tab, info = found[0]
            seen = args._seen
            if seen is None or seen["context"] != tab.context or seen["subject"] != info["subject"] or seen["to"] != info["to"]:
                return ToolResult.failure("The draft changed after it was checked; nothing was sent. Ask again to send it.")
            if not info["to"]:
                return ToolResult.failure("The draft has no recipient, so it wasn't sent.")
            node = await b.call(tab.context, _GMAIL_SEND_BUTTON_JS, raw=True)
            if not isinstance(node, dict) or "sharedId" not in node:
                return ToolResult.failure("Couldn't find Gmail's Send button.")
            await b.command("input.performActions", {"context": tab.context, "actions": [{"type": "pointer", "id": "nexus-mouse", "parameters": {"pointerType": "mouse"}, "actions": [
                {"type": "pointerMove", "x": 0, "y": 0, "origin": {"type": "element", "element": {"sharedId": node["sharedId"]}}},
                {"type": "pointerDown", "button": 0}, {"type": "pointerUp", "button": 0}]}]})
            await b.command("input.releaseActions", {"context": tab.context})
            for _ in range(20):
                await asyncio.sleep(0.5)
                after = await b.call(tab.context, _GMAIL_COMPOSE_JS)
                if isinstance(after, dict) and not after.get("composers"):
                    return ToolResult.success(f"Sent “{info['subject']}” to {', '.join(info['to'])}")
        except BrowserError as exc:
            return _fail(exc)
        return ToolResult.failure("Clicked Send, but the draft is still open; check Gmail for an error (e.g. an invalid address).")

    def describe(self, args):
        return "send the open Gmail draft"


def _opener():
    from nexus.platform import opener

    return opener()
