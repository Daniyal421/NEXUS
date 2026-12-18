"""Obvious requests go straight to the right tool, no tool-choosing model call.

The small local model often answers "set a timer" or "what's 23*47" without calling a
tool (and sometimes makes the result up); NEXUS then has to nudge it and generate
again, which costs 5–10 s. These patterns catch the unambiguous, single-step cases;
the tool still runs through the executor (same policy and approvals), and the model
only phrases the result. Anything compound or unclear falls through to the normal path.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from nexus.companion import calc


@dataclass
class Intent:
    tool: str
    args: dict[str, Any] = field(default_factory=dict)


_COMPOUND = re.compile(r"\b(?:and then|then|after that|afterwards|also|plus open|and open|and play|and close)\b", re.I)
_NUM_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
              "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30,
              "forty": 40, "forty-five": 45, "fifty": 50, "sixty": 60, "ninety": 90, "half an": 0.5, "half a": 0.5}
_UNIT = r"(?:h|hr|hrs|hours?|m|min|mins|minutes?|s|sec|secs|seconds?)"
_DUR = re.compile(rf"(\d+(?:\.\d+)?|{'|'.join(sorted(map(re.escape, _NUM_WORDS), key=len, reverse=True))})[\s-]*({_UNIT})\b", re.I)
_FILLER = {"set", "start", "make", "me", "a", "an", "the", "for", "of", "please", "can", "you", "could", "nexus", "timer",
           "countdown", "hey", "put", "on", "up", "quick", "new", "and"}


def _durations(text: str) -> tuple[str, str] | None:
    """('1 h 30 min', text without the duration) or None."""
    found = list(_DUR.finditer(text))
    if not found:
        return None
    parts = []
    for m in found:
        n = m.group(1).lower()
        value = _NUM_WORDS.get(n, None)
        parts.append(f"{value if value is not None else n} {m.group(2)}")
    return " ".join(parts), _DUR.sub(" ", text)


def _timer(t: str) -> Intent | None:
    low = t.lower()
    if not re.search(r"\b(timer|countdown)\b", low):
        return None
    if re.search(r"\b(cancel|stop|kill|clear|delete|remove)\b", low):
        m = re.search(r"\b(?:the|my)\s+([\w ]{1,30}?)\s+timer", low)
        which = "all" if re.search(r"\ball\b|\btimers\b", low) else (m.group(1).strip() if m else "all")
        return Intent("cancel_timer", {"which": which})
    if re.search(r"how (?:long|much time)|time left|remaining|\bleft\b", low):
        return Intent("list_timers")
    d = _durations(t)
    if d is None:
        return None
    duration, rest = d
    words = [w for w in re.findall(r"[a-z']+", rest.lower()) if w not in _FILLER]
    label = " ".join(words[:3])
    if len(words) > 3:  # probably not a plain timer request
        return None
    return Intent("set_timer", {"duration": duration, "label": label})


def _focus(t: str) -> Intent | None:
    low = t.lower()
    if not re.search(r"\b(focus (?:mode|session|time)|pomodoro|deep work)\b", low):
        return None
    if re.search(r"\b(stop|end|cancel|exit|turn off|finish)\b", low):
        return Intent("focus_mode", {"action": "stop"})
    d = _durations(t)
    minutes = 25.0
    if d:
        from nexus.tools.productivity import parse_duration

        secs = parse_duration(d[0])
        minutes = max(1.0, round((secs or 1500) / 60, 1))
    return Intent("focus_mode", {"action": "start", "minutes": minutes})


_TODO = r"(?:to-?\s?do|todo|task)(?:\s*list)?"


def _todo(t: str) -> Intent | None:
    low = t.lower().rstrip(".!?")
    m = re.fullmatch(rf"(?:please\s+)?(?:add|put|stick)\s+(.+?)\s+(?:to|on|onto)\s+(?:my|the)\s+{_TODO}", low)
    if m:
        items = [i.strip(" ,") for i in re.split(r",\s*(?:and\s+)?|\s+and\s+", m.group(1)) if i.strip(" ,")]
        return Intent("add_todo", {"items": items}) if items else None
    m = re.fullmatch(rf"(?:remove|delete)\s+(.+?)\s+from\s+(?:my|the)\s+{_TODO}", low)
    if m:
        return Intent("complete_todo", {"which": m.group(1), "action": "remove"})
    m = re.fullmatch(rf"(?:tick|cross|check)\s+off\s+(.+?)(?:\s+(?:on|from)\s+(?:my|the)\s+{_TODO})?"
                     rf"|(?:mark|set)\s+(.+?)\s+(?:as\s+)?(?:done|complete|completed|finished)", low)
    if m:
        return Intent("complete_todo", {"which": (m.group(1) or m.group(2)).strip(), "action": "done"})
    if re.search(rf"\b(?:what'?s|what is|read|show|list|tell me)\b.*\b{_TODO}\b|^(?:my\s+)?{_TODO}$"
                 r"|what (?:do|did) i (?:still )?(?:need|have) to do", low):
        return Intent("list_todos")
    return None


def _maths(t: str) -> Intent | None:
    low = t.strip().rstrip("?.! ")
    low = re.sub(r"^(?:hey\s+)?(?:nexus[, ]+)?", "", low, flags=re.I)
    m = re.fullmatch(r"(?:what(?:'s| is)|calculate|compute|how much is|work out|solve)\s+(.+)", low, re.I)
    expr = m.group(1) if m else low
    if not re.search(r"\d", expr) or not re.search(r"[-+*/^%×÷]|\b(?:times|plus|minus|divided|percent|of|sqrt|squared|"
                                                   r"cubed|power|root|factorial)\b", expr, re.I):
        return None
    if not m and not re.fullmatch(r"[\d\s.+\-*/^%()×÷x]+", expr):  # bare input must look like maths
        return None
    try:
        calc.evaluate(expr)
    except calc.CalcError:
        return None
    return Intent("calculate", {"expression": expr})


_UNIT_WORD = r"(?:degrees?\s+)?[a-z°/0-9]+(?:\s?(?:per|/)\s?[a-z]+)?"


def _convert(t: str) -> Intent | None:
    low = t.lower().strip().rstrip("?.!")
    m = re.fullmatch(rf"(?:convert\s+|what(?:'s| is)\s+|how (?:many|much) (?:is\s+)?)?(-?[\d.,]+)\s*({_UNIT_WORD})\s+"
                     rf"(?:to|in|into|as)\s+({_UNIT_WORD})", low)
    if not m:
        m2 = re.fullmatch(rf"how many\s+({_UNIT_WORD})\s+(?:are\s+)?(?:in|is)\s+(-?[\d.,]+)\s*({_UNIT_WORD})", low)
        if not m2:
            return None
        value, src, dst = m2.group(2), m2.group(3), m2.group(1)
    else:
        value, src, dst = m.group(1), m.group(2), m.group(3)
    src, dst = (re.sub(r"^degrees?\s+", "", u).strip() for u in (src, dst))
    try:
        v = float(value.replace(",", ""))
        calc.convert(v, src, dst)
    except (ValueError, calc.CalcError):
        return None
    return Intent("convert_units", {"value": v, "from_unit": src, "to_unit": dst})


def _mic(t: str) -> Intent | None:
    low = t.lower()
    if not re.search(r"\b(mic|microphone)\b", low) or re.search(r"\b(stop listening|mute yourself)\b", low):
        return None
    m = re.search(r"\b(\d{1,3})\s*(?:%|percent)", low)
    if m and re.search(r"\b(set|turn|put|volume|make)\b", low):
        return Intent("microphone", {"action": "volume", "percent": max(5, min(100, int(m.group(1))))})
    if re.search(r"\bunmute\b|\bturn (?:my |the )?mic(?:rophone)? (?:back )?on\b", low):
        return Intent("microphone", {"action": "unmute"})
    if re.search(r"\b(muted|working|on\b|status|can you hear|hear me|volume|level)", low):
        return Intent("microphone", {"action": "status"})
    return None


def _credits(t: str) -> Intent | None:
    low = t.lower()
    if re.search(r"\b(voice )?credits?\b.*\b(left|remaining|have|got|much|many|usage)\b|\b(left|remaining)\b.*\bcredits?\b"
                 r"|\belevenlabs\b.*\b(left|usage|credits?|quota)\b", low):
        return Intent("voice_credits")
    return None


_POLITE = r"^(?:(?:hey |ok |okay )?nexus[, ]+)?(?:(?:can|could|would) you |will you |please |pls |go |just |now )*"
_PLAY = re.compile(_POLITE + r"(?:play|put on|blast|queue up|throw on)\s+(?:me\s+)?(.+?)[.!?]*$", re.I)
_NOT_A_TITLE = re.compile(
    r"^(?:it|that|this|them|again|music|some music|something(?: .*)?|anything|a song|some songs?|songs?|the music|my music|"
    r"my playlist|(?:the )?(?:next|previous|last)(?: .*)?|back|on|pause|resume|along|around|a game|games?)$", re.I)
_VIDEO_WORDS = re.compile(r"\b(video|videos|how to|tutorial|trailer|episode|ep\.?|podcast|interview|review|documentary|"
                          r"vlog|walkthrough|gameplay|lets play|let's play|stream|news|explained|highlights)\b", re.I)
_ELSEWHERE = re.compile(r"\bon (spotify|vlc|mpv|my phone|the tv|soundcloud|apple music)\b|\bfrom my (files|folder|music)\b", re.I)


def _play(t: str) -> Intent | None:
    m = _PLAY.match(t)
    if not m:
        return None
    what = m.group(1).strip()
    if _ELSEWHERE.search(what):
        return None
    yt = re.search(r"\s+(?:on|from) youtube$", what, re.I)
    what = re.sub(r"\s+(?:on|from) youtube$", "", what, flags=re.I).strip()
    once = re.search(r"\b(?:just )?once\b|\bno loop\b|\bwithout (?:a )?loop(?:ing)?\b|\bnot looped\b", what, re.I)
    looped = re.search(r"\b(?:on (?:a )?loop|looped|on repeat|(?:an? )?(?:extended|1 hour|one hour) (?:version|loop))\b", what, re.I)
    what = re.sub(r"\b(?:just once|once|no loop|without (?:a )?loop(?:ing)?|not looped|on (?:a )?loop|looped|on repeat|"
                  r"(?:an? )?(?:extended|1 hour|one hour) (?:version|loop))\b", "", what, flags=re.I)
    what = re.sub(r"^(?:the song|the track|song|track|the soundtrack)\s+", "", what.strip(" ,"), flags=re.I).strip(" ,")
    what = re.sub(r"\s+(?:song|track)$", "", what, flags=re.I).strip()
    if len(what) < 2 or _NOT_A_TITLE.match(what) or re.match(r"(?:it|that|this|them)\b", what, re.I) \
            or re.search(r"\b(?:with me|games?|a round|catch|dead)\b", what, re.I) \
            or re.match(r"(?:some|any|a little|a bit of|nice|good|my|random|more)?\s*(?:music|songs?|tunes|beats|playlist)\b", what, re.I) \
            or _durations(what):
        return None
    if _VIDEO_WORDS.search(what):
        return Intent("play_youtube", {"query": what})
    if yt and not looped and re.search(r"\b(video|clip)\b", what, re.I):
        return Intent("play_youtube", {"query": what})
    return Intent("play_song", {"song": what, "loop": not once})


_SITES = {"google": "web", "the web": "web", "the internet": "web", "online": "web", "youtube": "youtube", "yt": "youtube",
          "wikipedia": "wikipedia", "wiki": "wikipedia", "reddit": "reddit", "github": "github", "amazon": "amazon",
          "maps": "maps", "google maps": "maps", "images": "images", "google images": "images"}
_SITE_RX = "|".join(sorted(map(re.escape, _SITES), key=len, reverse=True))
_SEARCH = (
    # "google undertale", "youtube megalovania", "search youtube for X", "search for X on reddit", "look up X on youtube"
    re.compile(_POLITE + rf"(?:search|look up|look for|find)\s+(?:on\s+)?({_SITE_RX})\s+(?:for\s+)?(.+?)[.!?]*$", re.I),
    re.compile(_POLITE + rf"(?:search(?: for)?|look up|look for|find)\s+(.+?)\s+(?:on|in|using)\s+({_SITE_RX})[.!?]*$", re.I),
    re.compile(_POLITE + r"(google|youtube)\s+(?!is\b|was\b|has\b|says?\b)(.+?)[.!?]*$", re.I),
    re.compile(_POLITE + r"(?:search (?:the web |online |the internet )?for|do a (?:google |web )?search (?:for|on))\s+(.+?)[.!?]*$", re.I),
)
_NOT_WEB = re.compile(r"\b(files?|folders?|director(?:y|ies)|my notes|memor(?:y|ies)|emails?|inbox|messages?|"
                      r"downloads|documents|desktop|in ~|on my (?:computer|pc|laptop|disk|drive)|tabs?|windows?|apps?)\b", re.I)


def _search(t: str) -> Intent | None:
    for i, rx in enumerate(_SEARCH):
        m = rx.match(t)
        if not m:
            continue
        if i == 0 or i == 2:
            site, query = m.group(1), m.group(2)
        elif i == 1:
            query, site = m.group(1), m.group(2)
        else:
            site, query = "google", m.group(1)
        query = query.strip(" ,\"'“”")
        if len(query) < 2 or _NOT_WEB.search(query):
            return None
        return Intent("browser_search", {"query": query, "site": _SITES[site.lower()]})
    return None


PARSERS = (_timer, _focus, _todo, _convert, _maths, _mic, _credits, _play, _search)


def parse(text: str) -> Intent | None:
    t = " ".join(text.strip().split())
    if not t or len(t) > 160 or _COMPOUND.search(t) or t.count("?") > 1 or re.search(r"[.!?]\s+\w", t.rstrip(".!?")):
        return None
    for p in PARSERS:
        try:
            hit = p(t)
        except Exception:
            hit = None
        if hit:
            return hit
    return None


PHRASE = ("You already handled this with a tool. The tool reported:\n{result}\n"
          "Tell the user in one or two short sentences, in character. Use the exact numbers and names from the "
          "report; don't add anything that isn't in it, and don't mention tools or how you got it. "
          "If it failed, say so plainly.")
