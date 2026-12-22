"""Working out what the user meant before searching or playing something.

Speech recognition mishears names ("under tail" for Undertale, "the weekend" for The
Weeknd) and typing adds typos. Search engines fix some of these, but not when the
garbled version is also a real phrase. So NEXUS gathers evidence (search suggestions
and the top result titles for what it heard) and lets the local model pick what was
most likely meant. Corrected names are remembered and fed back to the speech
recogniser as vocabulary, so it hears them right next time.

Only the words the user asked to search for leave the machine (to Google's suggestion
service and YouTube), never text that looks like a secret, and nothing at all when
web access is switched off.
"""
from __future__ import annotations

import asyncio
import difflib
import json
import logging
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

log = logging.getLogger("nexus.resolve")

SUGGEST_URL = "https://suggestqueries.google.com/complete/search"
YOUTUBE_RESULTS = "https://www.youtube.com/results?search_query="
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0",
    "Accept-Language": "en-GB,en;q=0.8",
    "Cookie": "CONSENT=YES+1; SOCS=CAI",  # skip the EU cookie wall
}

CORRECT_PROMPT = """You fix search requests that came through speech recognition or quick typing.
Heard: "{query}"
What {site} suggests for it: {suggestions}
Top results for it: {titles}

Reply with ONLY the search the person most likely meant: fix misheard or misspelled names of
games, songs, artists, films, apps and places (for example "under tail" means "Undertale",
"the weekend" means "The Weeknd", "hollow night silk song" means "Hollow Knight Silksong").
Use the suggestions and results as evidence. Keep every part of the request: only fix
words, never drop or add any. If it already looks right, repeat it unchanged."""


@dataclass(slots=True)
class Resolution:
    query: str
    heard: str

    @property
    def corrected(self) -> bool:
        return _compact(self.query) != _compact(self.heard)

    def note(self) -> str:
        return f" (heard “{self.heard}”, took it as “{self.query}”)" if self.corrected else ""


@dataclass(slots=True)
class Video:
    id: str
    title: str
    seconds: int | None  # None for live streams
    views: int
    channel: str = ""

    @property
    def url(self) -> str:
        return f"https://www.youtube.com/watch?v={self.id}"


def _compact(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.casefold())


def _client(timeout: float = 6):
    import httpx

    from nexus.tools.web import _check_each_hop  # refuses local/private addresses on every redirect

    return httpx.AsyncClient(timeout=timeout, follow_redirects=True, headers=_HEADERS,
                             event_hooks={"request": [_check_each_hop]})


def allowed(s, text: str) -> bool:
    from nexus.security.secrets import contains_secret

    return bool(s.config.tools.web_access) and not contains_secret(text)


# ── evidence ─────────────────────────────────────────────────────────────

async def suggestions(query: str, site: str = "web") -> list[str]:
    params = {"client": "firefox", "q": query}
    if site == "youtube":
        params["ds"] = "yt"
    try:
        async with _client(timeout=4) as c:
            r = await c.get(SUGGEST_URL, params=params)
        return [str(x) for x in r.json()[1][:6]]
    except Exception as exc:
        log.debug("suggestions failed: %s", exc)
        return []


def _seconds(text: str | None) -> int | None:
    if not text:
        return None
    total = 0
    for part in text.strip().split(":"):
        if not part.isdigit():
            return None
        total = total * 60 + int(part)
    return total


def parse_videos(page: str) -> list[Video]:
    m = re.search(r"var ytInitialData\s*=\s*(\{.*?\});\s*</script>", page, re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(1))
    except ValueError:
        return []
    out: list[Video] = []

    def walk(o: Any) -> None:
        if isinstance(o, dict):
            v = o.get("videoRenderer")
            if isinstance(v, dict) and v.get("videoId"):
                title = "".join(r.get("text", "") for r in v.get("title", {}).get("runs", []))
                views = re.sub(r"\D", "", v.get("viewCountText", {}).get("simpleText", "") or "")
                channel = "".join(r.get("text", "") for r in v.get("ownerText", {}).get("runs", []))
                out.append(Video(v["videoId"], title, _seconds(v.get("lengthText", {}).get("simpleText")),
                                 int(views) if views else 0, channel))
            for x in o.values():
                walk(x)
        elif isinstance(o, list):
            for x in o:
                walk(x)

    walk(data)
    return out


async def youtube_videos(query: str) -> list[Video]:
    try:
        async with _client(timeout=8) as c:
            r = await c.get(YOUTUBE_RESULTS + quote_plus(query))
        return parse_videos(r.text) if r.status_code == 200 else []
    except Exception as exc:
        log.debug("YouTube search failed: %s", exc)
        return []


# ── understanding ────────────────────────────────────────────────────────

def _confirmed(query: str, suggested: list[str], titles: list[str]) -> bool:
    """What was heard clearly exists as said: no need to ask the model."""
    q = _compact(query)
    if not q:
        return True
    hits = sum(q in _compact(t) for t in titles[:5])
    return hits >= 2 or (bool(suggested) and _compact(suggested[0]) == q and hits >= 1)


def _sane(answer: str, heard: str) -> str | None:
    a = answer.strip().strip("\"'“”‘’`").strip()
    a = re.sub(r"^(?:search(?: for)?|query|answer)\s*:\s*", "", a, flags=re.I).strip()
    if not a or "\n" in a or len(a) > len(heard) * 2 + 25:
        return None
    ca, ch = _compact(a), _compact(heard)
    if difflib.SequenceMatcher(None, ca, ch).ratio() < 0.45 or len(ca) < 0.75 * len(ch):
        return None  # it rewrote or shortened the request rather than fixing a word or two
    return a


async def understand(s, heard: str, *, site: str = "web", titles: list[str] | None = None) -> Resolution:
    """Best guess at what was meant; falls back to what was heard on any problem."""
    heard = " ".join(heard.split())
    if not heard or not allowed(s, heard):
        return Resolution(heard, heard)
    try:
        if titles is None:
            sug, vids = await asyncio.gather(suggestions(heard, site),
                                             youtube_videos(heard) if site == "youtube" else asyncio.sleep(0, []))
            titles = [v.title for v in vids[:6]]
        else:
            sug = await suggestions(heard, site)
        if _confirmed(heard, sug, titles):
            return Resolution(heard, heard)
        from nexus.ai.provider import ChatMessage, collect

        prompt = CORRECT_PROMPT.format(query=heard, site="Google" if site == "web" else site.capitalize(),
                                       suggestions="; ".join(sug[:5]) or "none",
                                       titles="; ".join(t[:80] for t in titles[:6]) or "none")
        out = await asyncio.wait_for(collect(s.models.provider.stream_chat(
            s.models.active, [ChatMessage("user", prompt)],
            options=s.models.options(temperature=0.0, max_output_tokens=40, think=False))), 12)
        fixed = _sane(out.text, heard) or heard
    except Exception as exc:
        log.debug("couldn't work out %r: %s", heard, exc)
        fixed = heard
    res = Resolution(fixed, heard)
    if res.corrected:
        log.info("Understood %r as %r", heard, fixed)
        learn(s, heard, fixed)
    return res


TIDY_PROMPT = """This sentence came from speech recognition and may contain misheard names (games, songs,
artists, films, apps, people, places) or typos. Rewrite it with those fixed. Change nothing
else. If nothing needs fixing, repeat it exactly.
Sentence: {text}
Fixed:"""


def _tidy_prompt(heard: str, blocked_nose: bool) -> str:
    if not blocked_nose:
        return TIDY_PROMPT.format(text=heard)
    from nexus.voice.nasal import HINT

    return TIDY_PROMPT.replace("Sentence:", HINT + " Fix those words too.\nSentence:").format(text=heard)


def _tidy_ok(fixed: str, heard: str) -> bool:
    a, b = _compact(fixed), _compact(heard)
    return bool(a) and abs(len(a) - len(b)) <= max(4, len(b) // 5) and difflib.SequenceMatcher(None, a, b).ratio() >= 0.8


async def tidy(s, heard: str, *, blocked_nose: bool = False) -> str:
    """Fix misheard names in a spoken request, locally (no network). Returns the request
    unchanged if the model is slow, unsure or rewrites more than a word or two."""
    if len(heard.split()) < 3 or len(heard) > 300:
        return heard
    try:
        from nexus.ai.provider import ChatMessage, collect

        out = await asyncio.wait_for(collect(s.models.provider.stream_chat(
            s.models.active, [ChatMessage("user", _tidy_prompt(heard, blocked_nose))],
            options=s.models.options(temperature=0.0, max_output_tokens=80, think=False))), 3)
    except Exception as exc:
        log.debug("tidy skipped: %s", exc)
        return heard
    fixed = " ".join(out.text.strip().strip("\"'“”").split())
    if fixed.lower().startswith("fixed:"):
        fixed = fixed[6:].strip()
    if not _tidy_ok(fixed, heard) or fixed.rstrip(".?!") == heard.rstrip(".?!"):
        return heard
    log.info("Understood %r as %r", heard, fixed)
    learn(s, heard, fixed)
    return fixed


# ── picking a video ──────────────────────────────────────────────────────

_LOOPY = re.compile(r"\b(loop(?:ed)?|extended|1\s*hour|one hour|\d+\s*hours?|\d+\s*hrs?|\d+\s*min(?:ute)?s?\s*loop)\b", re.I)
_OFFICIAL = re.compile(r"\b(official|audio|ost|soundtrack|music video|topic)\b", re.I)
_UNWANTED = ("reaction", "reacts", "cover", "remix", "nightcore", "slowed", "sped up", "speed up", "reverb", "8d",
             "tutorial", "piano", "karaoke", "instrumental", "live", "meme", "but ", "kid", "parody", "lesson",
             "guitar", "drum", "bass boosted", "shorts", "ringtone", "explained", "analysis", "ranking", "best part")
# "1 Hour", "10 hours", "15 Min" in a title: how long the upload says it is
_CLAIMED = re.compile(r"\b(\d+|one|ten)\s*(hours?|hrs?|h|min(?:ute)?s?)\b", re.I)


def _claimed_seconds(title: str) -> int:
    m = _CLAIMED.search(title)
    if not m:
        return 0
    n = {"one": 1, "ten": 10}.get(m.group(1).lower()) or int(m.group(1))
    return n * (60 if m.group(2).lower().startswith("m") else 3600)
_STOP = {"the", "a", "an", "by", "of", "song", "music", "on", "youtube", "play", "to", "and", "&", "ft", "feat"}


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9']+", text.casefold()) if w not in _STOP]


def score(video: Video, want: str, *, loop: bool, music: bool = True, rank: int = 0) -> float:
    title = video.title.casefold()
    words = _words(want)
    title_compact = _compact(video.title + " " + video.channel)
    matched = sum(1 for w in words if w in title_compact) / max(1, len(words))
    if matched < 0.6:
        return -99.0
    sc = 4.0 * matched - 0.25 * rank + math.log10(video.views + 10) / 2
    if video.seconds is None:
        sc -= 3  # a live stream
    elif video.seconds < 61:
        sc -= 6  # a short
    if music:
        for bad in _UNWANTED:
            if bad in title and bad.strip() not in want.casefold():
                sc -= 4
        is_loop = bool(_LOOPY.search(title)) or (video.seconds or 0) >= 20 * 60
        claimed = _claimed_seconds(video.title)
        if claimed and video.seconds and video.seconds < 0.8 * claimed:
            sc -= 3  # "1 Hour" on a 27-minute upload: usually a medley of other songs, not this one looped
        if loop:
            sc += 4 if is_loop else 0
            if video.seconds and video.seconds > 4 * 3600:
                sc -= 1  # 10-hour uploads are often low quality
        elif is_loop:
            sc -= 1
        if _OFFICIAL.search(title + " " + video.channel.casefold()):
            sc += 1
    return sc


def pick(videos: list[Video], want: str, *, loop: bool, music: bool = True) -> Video | None:
    ranked = sorted(((score(v, want, loop=loop, music=music, rank=i), v) for i, v in enumerate(videos[:15])),
                    key=lambda x: -x[0])
    return ranked[0][1] if ranked and ranked[0][0] > -50 else None


def is_loop_video(v: Video) -> bool:
    return bool(_LOOPY.search(v.title)) or (v.seconds or 0) >= 20 * 60


async def find_song(s, heard: str, *, loop: bool = True) -> tuple[Resolution, Video | None]:
    """Work out the song and pick the best (preferably looped) video for it."""
    first = await youtube_videos(heard) if allowed(s, heard) else []
    res = await understand(s, heard, site="youtube", titles=[v.title for v in first[:6]])
    pool: list[Video] = []
    if loop:
        pool = await youtube_videos(res.query + " loop")
        best = pick(pool, res.query, loop=True)
        if best and is_loop_video(best):
            return res, best
    pool = (first if not res.corrected else await youtube_videos(res.query)) + pool
    return res, pick(pool, res.query, loop=loop)


async def find_video(s, heard: str) -> tuple[Resolution, Video | None]:
    first = await youtube_videos(heard) if allowed(s, heard) else []
    res = await understand(s, heard, site="youtube", titles=[v.title for v in first[:6]])
    videos = first if not res.corrected else await youtube_videos(res.query)
    return res, pick(videos, res.query, loop=False, music=False)


# ── vocabulary for the speech recogniser ─────────────────────────────────

DEFAULT_WORDS = ("NEXUS", "Hyprland", "Arch Linux")
MAX_WORDS = 48  # whisper reads up to ~220 tokens of prompt
_UTILITY = re.compile(r"\b(?:about|settings|preferences|rename|manager|monitor|viewer|editor|terminal|files|store|"
                      r"cmake|htop|gtk|qt|xfce|cosmic|connect|effects|wine|uninstall|config|panel|tweaks)\b", re.I)


def _vocab_file(s) -> Path:
    return Path(s.config.paths.data_dir) / "vocabulary.json"


def vocabulary(s) -> list[str]:
    try:
        words = json.loads(_vocab_file(s).read_text())
        return [str(w) for w in words][:MAX_WORDS]
    except (OSError, ValueError):
        return []


def learn(s, heard: str, meant: str) -> None:
    """Remember the corrected name(s) so the recogniser spells them right next time."""
    heard_words = set(heard.casefold().split())
    new = [w for w in re.findall(r"[A-Z][\w'’-]*(?:\s+[A-Z][\w'’-]*)*", meant) if w.casefold() not in heard_words]
    new += [w for w in meant.split() if w.casefold() not in heard_words and w.isalpha() and len(w) > 3
            and not any(w in n for n in new)] if not new else []
    if not new:
        return
    words = [w for w in vocabulary(s) if w not in new]
    words = (new + words)[:MAX_WORDS]
    try:
        f = _vocab_file(s)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(words))
    except OSError:
        pass


def stt_prompt(s) -> str:
    """A short hint for whisper: names it should spell this way."""
    # learned names, minus filler a correction once picked up ("No", "about")
    learned = [w for w in vocabulary(s) if len(w) >= 4 and w[:1].isupper()]
    apps: list[str] = []
    if getattr(s, "apps", None) is not None:  # "Sober", "Prism Launcher": spelled right when said
        try:
            apps = [a.name for a in s.apps.all() if len(a.name) <= 16 and len(a.name.split()) <= 2
                    and a.name.replace(" ", "").isalpha() and not _UTILITY.search(a.name)]
        except Exception:
            apps = []
    words = list(dict.fromkeys([*learned, *DEFAULT_WORDS, *apps]))[:MAX_WORDS]
    return ", ".join(words) + "."
