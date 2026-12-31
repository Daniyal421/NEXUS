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
# a word number needs a space before its unit, so "I am" isn't "a m" (one minute)
_DUR = re.compile(rf"(\d+(?:\.\d+)?[\s-]*|\b(?:{'|'.join(sorted(map(re.escape, _NUM_WORDS), key=len, reverse=True))})[\s-]+)({_UNIT})\b", re.I)
_FILLER = {"set", "start", "make", "me", "a", "an", "the", "for", "of", "please", "can", "you", "could", "nexus", "timer",
           "countdown", "hey", "put", "on", "up", "quick", "new", "and"}


def _durations(text: str) -> tuple[str, str] | None:
    """('1 h 30 min', text without the duration) or None."""
    found = list(_DUR.finditer(text))
    if not found:
        return None
    parts = []
    for m in found:
        n = m.group(1).strip(" -").lower()
        value = _NUM_WORDS.get(n, None)
        parts.append(f"{value if value is not None else n} {m.group(2)}")
    return " ".join(parts), _DUR.sub(" ", text)




def _stopwatch(t: str) -> Intent | None:
    low = t.lower().strip(" .!?")
    m = _SNOOZE.match(low)
    if m:
        n = m.group(1) or m.group(2)
        minutes = _NUM_WORDS.get(n, None) if n and not n.isdigit() else (int(n) if n else 5)
        return Intent("timer_control", {"action": "snooze", "minutes": float(minutes)}) if minutes else None
    if not re.search(r"\b(stopwatch|stop watch|timer)\b", low):
        return None
    if re.search(r"\bstop ?watch\b", low):
        if re.search(r"\b(stop|end|finish)\b(?!\s*watch)", low.replace("stop watch", "stopwatch")):
            return Intent("stopwatch", {"action": "stop"})
        if re.search(r"\b(how long|check|time on|what'?s)\b", low):
            return Intent("stopwatch", {"action": "check"})
        if re.search(r"\b(pause|hold)\b", low):
            return Intent("timer_control", {"action": "pause", "which": "all"})
        if re.search(r"\b(resume|continue|unpause)\b", low):
            return Intent("timer_control", {"action": "resume", "which": "all"})
        if re.search(r"\b(start|begin|run|set)\b", low):
            return Intent("stopwatch", {"action": "start"})
        return None
    if re.match(_POLITE + r"(?:pause|hold)\s+(?:the |my )?timers?$", low, re.I):
        return Intent("timer_control", {"action": "pause", "which": "all"})
    if re.match(_POLITE + r"(?:resume|unpause|continue|restart)\s+(?:the |my )?timers?$", low, re.I):
        return Intent("timer_control", {"action": "resume", "which": "all"})
    return None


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


_NOT_NAME = {"a", "an", "the", "something", "what", "later", "back", "too", "now", "from", "as", "anymore",
             "again", "tomorrow", "soon", "me", "him", "her", "them", "it", "that", "this", "up"}
_NAME = r"([A-Za-z][A-Za-z'\-]*(?: (?!(?:too|now|from|as|any ?more)\b)[A-Za-z][A-Za-z'\-]*)?)"


def _rename(t: str) -> Intent | None:
    raw = t.strip().rstrip(" .!?")
    low = raw.lower()
    if re.fullmatch(r"(?:hey |so )?(?:what'?s|what is) your name|who are you|what do i call you|what are you called", low):
        return Intent("assistant_name", {"action": "status"})
    m = re.match(rf"(?:please |can you |could you )?(?:also answer to|also respond to|answer to|respond to)\s+{_NAME}(?: too| as well)?$", raw, re.I)
    if m:
        return Intent("assistant_name", {"action": "add", "name": m.group(1)})
    m = re.match(rf"(?:please )?(?:stop|don'?t|do not) (?:answering|responding|answer|respond) to\s+{_NAME}(?: any ?more)?$", raw, re.I)
    if m:
        return Intent("assistant_name", {"action": "remove", "name": m.group(1)})
    m = (re.match(rf"(?:please |can you |could you )?(?:rename yourself(?: to)?|change your name to|call yourself)\s+{_NAME}$", raw, re.I)
         or re.match(rf"(?:from now on |okay |ok )?your (?:new )?name is(?: now)?\s+{_NAME}(?: from now on| now)?$", raw, re.I)
         or re.match(rf"(?:from now on )?(?:i'?ll|i will|i'm going to|im going to) call you\s+{_NAME}(?: from now on)?$", raw, re.I))
    if m and not set(m.group(1).lower().split()) & _NOT_NAME:
        return Intent("assistant_name", {"action": "rename", "name": m.group(1)})
    return None


_HOMELAB_APPS = r"(pi-?hole|pi hole|jellyfin|nextcloud|immich|syncthing|home assistant|uptime kuma|dockge|sonarr|radarr|prowlarr|qbittorrent)"


def _homelab(t: str) -> Intent | None:
    low = t.lower().strip(" ?.!")
    app = re.search(rf"\b{_HOMELAB_APPS}\b", low)
    lab = re.search(r"\bhome ?lab\b", low)
    if not (app or lab):
        return None
    name = app.group(1) if app else ""
    if re.search(r"\b(restart|reboot|bounce)\b", low):
        return Intent("homelab", {"action": "restart", "app": name}) if name else None
    if re.search(r"\b(update|upgrade)\b", low):
        return Intent("homelab", {"action": "update", "app": name})
    if re.search(r"\blogs?\b", low):
        return Intent("homelab", {"action": "logs", "app": name}) if name else None
    if re.search(r"\b(urls?|address(?:es)?|links?|where (?:do|can) i open)\b", low):
        return Intent("homelab", {"action": "urls"})
    if lab and re.search(r"\b(how|status|running|up|ok|okay|healthy|doing|check)\b", low):
        return Intent("homelab", {"action": "status"})
    return None


def _pomodoro(t: str) -> Intent | None:
    low = t.lower()
    if not re.search(r"\bpomodoro|\btomato timer", low) and not (
            re.search(r"\b(skip|end) (the |my )?break\b", low)):
        return None
    if re.search(r"\b(how|status|left|remaining|where am i)\b", low):
        return Intent("pomodoro", {"action": "status"})
    if re.search(r"\b(skip|next)\b", low):
        return Intent("pomodoro", {"action": "skip"})
    if re.search(r"\b(stop|end|cancel|quit|finish|turn off)\b", low):
        return Intent("pomodoro", {"action": "stop"})
    args: dict = {"action": "start"}
    m = re.search(r"(\d+)\s*(?:rounds?|pomodoros|sessions|cycles)", low)
    if m:
        args["rounds"] = max(1, min(12, int(m.group(1))))
    m = re.search(r"(\d+)\s*(?:/|and|-|by)\s*(\d+)", low)  # "50/10", "50 and 10"
    if m:
        args["work"], args["short_break"] = float(m.group(1)), float(m.group(2))
    else:
        m = re.search(r"(\d+)\s*(?:min(?:ute)?s?)?\s*(?:work|focus|sessions?|pomodoros?)\b", low) or \
            re.search(r"(?:pomodoros?|work)\s*(?:of|for)?\s*(\d+)\s*min", low)
        if m:
            args["work"] = float(m.group(1))
        m = re.search(r"(\d+)\s*(?:min(?:ute)?s?)?\s*(?:short\s*)?breaks?", low)
        if m:
            args["short_break"] = float(m.group(1))
    return Intent("pomodoro", args)


def _focus(t: str) -> Intent | None:
    low = t.lower()
    if not re.search(r"\b(focus (?:mode|session|time)|deep work)\b", low):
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
# "Nexus, play X" is sometimes heard as "Next is play X"
_PLAY = re.compile(r"^(?:next (?:is|us)[,.]?\s+)?" + _POLITE.removeprefix("^") + r"(?:play|put on|blast|queue up|throw on)[,:]?\s+(?:me\s+)?(.+?)[.!?]*$", re.I)
# "on loop" as speech-to-text hears it at the end of a request: "or Noop", "on NUP", "in a loup"
_MISHEARD_LOOP = re.compile(r"[\s,]+(?:on|or|in|an|and)\s+(?:a\s+)?(?:noop|nup|nupe|loup|loupe|lupe?|lube|loo|lewp|loops)$", re.I)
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
    yt = re.search(r"\s+(?:on|from) youtube(?:,?\s+(?:for me|please|now))*$", what, re.I)
    what = re.sub(r"\s+(?:on|from) youtube(?:,?\s+(?:for me|please|now))*$", "", what, flags=re.I).strip()
    what = _MISHEARD_LOOP.sub(" on loop", what)
    # "for 2 hours" / "for the next 30 minutes": on repeat, and stop after that long
    minutes = 0.0
    span = re.search(r"[\s,]+for (?:the next |about |like )?(\d+(?:\.\d+)?|an?|one|two|three|four|five|six|ten|half an?)\s*"
                     r"(hours?|hrs?|h|minutes?|mins?)(?: straight)?$", what, re.I)
    if span:
        n = span.group(1).lower()
        value = 0.5 if n.startswith("half") else float(_NUM_WORDS.get(n, n) if not n[0].isdigit() else n)
        minutes = value * (60 if span.group(2).lower().startswith("h") else 1)
        what = what[:span.start()] + " on loop"
    once = re.search(r"\b(?:just )?once\b|\bno loop\b|\bwithout (?:a )?loop(?:ing)?\b|\bnot looped\b", what, re.I)
    looped = re.search(r"\b(?:on (?:a )?loop|looped|on repeat|(?:an? )?(?:extended|1 hour|one hour) (?:version|loop))\b", what, re.I)
    what = re.sub(r"\b(?:just once|once|no loop|without (?:a )?loop(?:ing)?|not looped|on (?:a )?loop|looped|on repeat|"
                  r"(?:an? )?(?:extended|1 hour|one hour) (?:version|loop))\b", "", what, flags=re.I)
    what = re.sub(r"^(?:the song|the track|song|track|the soundtrack)\s+", "", what.strip(" ,"), flags=re.I).strip(" ,")
    what = re.sub(r"\s+(?:song|track)$", "", what, flags=re.I).strip()
    game = _game(what)
    if game:
        return Intent("launch_game", {"game": game})
    if len(what) < 2 or _NOT_A_TITLE.match(what) or re.match(r"(?:it|that|this|them)\b", what, re.I) \
            or re.search(r"\b(?:with me|games?|a round|catch|dead)\b", what, re.I) \
            or re.match(r"(?:some|any|a little|a bit of|nice|good|my|random|more)?\s*(?:music|songs?|tunes|beats|playlist)\b", what, re.I) \
            or _durations(what):
        return None
    if _VIDEO_WORDS.search(what):
        return Intent("play_youtube", {"query": what})
    if yt and not looped and re.search(r"\b(video|clip)\b", what, re.I):
        return Intent("play_youtube", {"query": what})
    if minutes:
        return Intent("play_song", {"song": what, "loop": True, "minutes": minutes})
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


def _game(what: str) -> str | None:
    """The game's name if `what` is clearly an installed game ("smash", "minecraft horrorland")."""
    from nexus.desktop import games

    what = re.sub(r"^(?:the game|a game of|a round of|some)\s+", "", what.strip(), flags=re.I)
    what = re.sub(r"\s+(?:game|on (?:eden|steam|prism))$", "", what, flags=re.I).strip()
    if len(what) < 3:
        return None
    try:
        best, score, _ = games.match(what)
    except Exception:
        return None
    return best.name if best is not None and score >= 0.9 else None


_LAUNCH = re.compile(_POLITE + r"(?:launch|lunch|start|boot up|boot|fire up|load up|open|run)\s+(?:up\s+)?(?:the game\s+)?(.+?)[.!?]*$", re.I)
_NOT_AN_APP = re.compile(r"[./:]|\b(?:file|folder|tab|link|page|website|site|door|window|timer|youtube|google)\b", re.I)
_APPS = None  # set by the orchestrator: the installed-application index


def _launch(t: str) -> Intent | None:
    m = _LAUNCH.match(t)
    if not m:
        return None
    # an installed app, when it's clearly one ("open sober", "launch steam", "open prism launcher")
    what = re.sub(r"^(?:the|my|app|application)\s+", "", m.group(1).strip(), flags=re.I)
    what = re.sub(r"\s+(?:app|application)$", "", what, flags=re.I)
    app, score = None, 0.0
    if _APPS is not None and what and len(what.split()) <= 4 and not _NOT_AN_APP.search(what):
        try:
            app, score = _APPS.best(what)
        except Exception:
            app = None
    if app is not None and score >= 0.95:  # its exact name beats a game that runs inside it
        return Intent("open_application", {"application": app.name})
    game = _game(m.group(1))
    if game:
        return Intent("launch_game", {"game": game})
    return Intent("open_application", {"application": app.name}) if app is not None and score >= 0.85 else None


# "lock my computer", including how it gets misheard ("knock my computer", "clock the screen")
_LOCK = re.compile(_POLITE + r"(?:lock|locked|lok|knock|knocked|clock|block|look|luck|log|lug)\s+(?:up\s+)?"
                   r"(?:my|the|this|by|ma|me)?\s*(?:computer|cobputer|screen|laptop|pc|machine|desktop|system|device)"
                   r"(?:\s+(?:now|please|for me))?[.!?]*$", re.I)


def _lock(t: str) -> Intent | None:
    return Intent("lock_screen", {}) if _LOCK.match(t) or re.match(_POLITE + r"lock\s+(?:it|up)[.!?]*$", t, re.I) else None


# "sync my login screen", "match the boot menu to my wallpaper" (Nimbus GRUB + SDDM theme)
_BOOT_THING = r"(?:boot(?:\s+menu|\s+screen)?|grub|log\s?in(?:\s+screen)?|sddm)(?:\s+(?:theme|screen|menu))?"
_BOOT_THEME = re.compile(_POLITE + r"(?:sync|update|refresh|re-?colou?r|match|redo)\s+(?:up\s+)?(?:my\s+|the\s+)?" + _BOOT_THING
                         + r"(?:\s+(?:and|&)\s+(?:my\s+|the\s+)?" + _BOOT_THING + r")?"
                         + r"(?:\s+(?:to|with)\s+(?:my\s+|the\s+)?(?:new\s+)?wallpaper)?(?:\s+(?:now|please|for me))?[.!?]*$", re.I)


def _boot_theme(t: str) -> Intent | None:
    return Intent("sync_boot_theme", {}) if _BOOT_THEME.match(t) else None


_MUSIC_WORDS = r"(?:the |this |that )?(?:music|song|track|tune|video)"


def _music(t: str) -> Intent | None:
    low = re.sub(_POLITE, "", t.lower().strip().rstrip(".!?"))
    if re.fullmatch(rf"(?:skip|next)(?: {_MUSIC_WORDS})?|skip (?:it|this(?: one)?)|(?:play )?(?:the )?next (?:song|track)|"
                    rf"(?:go to |play )?(?:a )?different song", low):
        return Intent("music", {"action": "skip"})
    if re.fullmatch(r"(?:play |put on |find )?(?:something|songs?|more|music|stuff)(?: else)? (?:like|similar to) (?:this|that|it)(?: one| song)?"
                    r"|more (?:songs )?like (?:this|that)(?: one)?|(?:start )?(?:a )?(?:radio|mix) (?:of|from|based on) (?:this|that)(?: song)?", low):
        return Intent("music", {"action": "similar"})
    if re.fullmatch(rf"(?:pause|hold) {_MUSIC_WORDS}", low):
        return Intent("music", {"action": "pause"})
    if re.fullmatch(rf"(?:resume|unpause|continue) {_MUSIC_WORDS}|(?:play|start) {_MUSIC_WORDS} again", low):
        return Intent("music", {"action": "resume"})
    if re.fullmatch(rf"(?:stop|kill|turn off) {_MUSIC_WORDS}", low):
        return Intent("music", {"action": "stop"})
    # Looser wording, as people actually say it: "stop playing", "it's still playing, stop playing it",
    # "turn the music off", "pause it" (but never "don't stop playing").
    if len(low) <= 70 and not re.search(r"\b(?:don'?t|do not|never|no need to)\b", low):
        if re.search(rf"\b(?:stop|kill|end|cut|shut off) (?:playing(?: (?:it|that|this|the music|music|the song|that song|this song))?(?: now| please)?$|{_MUSIC_WORDS}\b)"
                     rf"|\bturn {_MUSIC_WORDS} off\b|\bshut {_MUSIC_WORDS} off\b", low):
            return Intent("music", {"action": "stop"})
        if re.fullmatch(rf"pause(?: (?:it|that|this|playing|playback|for a (?:sec|second|bit|moment)))?|pause the (?:music|song|video|playback)", low):
            return Intent("music", {"action": "pause"})
        if re.fullmatch(r"(?:resume|unpause)(?: (?:it|that|playing|playback|the music|the song))?|(?:keep|continue) playing", low):
            return Intent("music", {"action": "resume"})
    if re.fullmatch(r"(?:what(?:'s| is) (?:in |on )?(?:the |my )?queue|show (?:me )?(?:the |my )?queue|what(?:'s| is| comes) (?:up )?next)", low):
        return Intent("music", {"action": "show_queue"})
    if re.fullmatch(r"(?:clear|empty) (?:the |my )?queue", low):
        return Intent("music", {"action": "clear_queue"})
    if re.fullmatch(r"what(?:'s| is) (?:this|that|the) (?:song|track|tune|music)(?: called)?|what song is (?:this|that|playing)"
                    r"|what(?:'s| is) playing(?: right now| now)?|name (?:of )?this song|who (?:sings|made) (?:this|that)(?: song)?", low):
        return Intent("now_playing")
    m = re.fullmatch(r"(?:queue(?: up)?|add)\s+(.+?)(?:\s+to (?:the |my )?queue)?|play\s+(.+?)\s+(?:next|after this(?: one| song)?)"
                     r"|(.+?)\s+after this(?: one| song)?", low)
    if m:
        song = (m.group(1) or m.group(2) or m.group(3) or "").strip(" ,")
        song = re.sub(r"^(?:the song|song|track)\s+", "", song)
        if len(song) >= 2 and not re.fullmatch(r"(?:it|that|this|them|something|a song|some music|music)", song) \
                and not (m.group(1) and not re.search(r"\bqueue\b", low) and low.startswith("add")):
            return Intent("queue_song", {"song": song})
    return None


def _phone(t: str) -> Intent | None:
    low = t.lower().strip().rstrip(".!?")
    if re.search(r"\b(?:ring|find|call) my phone\b|\bwhere(?:'s| is) my phone\b|\bmake my phone ring\b|\bcan(?:'t|not) find my phone\b", low):
        return Intent("phone", {"action": "ring"})
    if re.search(r"\b(?:read|show|what(?:'s| was| is)|any|did i get|have i got)\b.*\b(?:texts?|sms|messages?) (?:on|from) my phone\b"
                 r"|\bread (?:me )?my (?:last |latest |new )?(?:texts?|sms)\b|\bdid (?:anyone|somebody|someone) text me\b"
                 r"|\bany (?:new )?texts\b|\bmy (?:last|latest) text\b", low):
        return Intent("phone_messages")
    if re.fullmatch(r"(?:(?:please |can you |could you )?send|share|copy) (?:this|that|it|my clipboard|the clipboard) to my phone", low):
        return Intent("phone", {"action": "clipboard"})
    if re.search(r"\bphone(?:'s)? (?:battery|charge)\b|\bbattery (?:on|of) my phone\b|\bis my phone (?:charging|connected)\b", low):
        return Intent("phone_status")
    return None


def _health(t: str) -> Intent | None:
    low = t.lower().strip().rstrip(".!?")
    if re.search(r"\bhow(?:'s| is) (?:my |the )?(?:laptop|computer|pc|system|machine)(?: doing| holding up)?\b"
                 r"|\b(?:is|why is) (?:my |the )?(?:laptop|computer|pc|gpu|cpu)\s+(?:so\s+)?(?:overheating|hot|slow|lagging|laggy|running hot)\b"
                 r"|\b(?:gpu|cpu) (?:temp|temperature)s?\b|\bsystem health\b|\bhealth check\b", low):
        return Intent("laptop_health")
    return None


_SNOOZE = re.compile(_POLITE + r"(?:snooze(?: it| that| the timer)?(?: for (\w+) (?:more )?minutes?)?|(\w+) more minutes)[.!?]*$", re.I)


_AREA = re.compile(r"\b(?:let me (?:show|select|pick|draw)|i'?ll (?:show|select|pick|draw)|(?:select|pick|choose|draw (?:a box|around))"
                   r"(?: an?| the)? (?:area|region|part|bit|section|box)|(?:look at|what(?:'s| is)) (?:this|that) (?:area|region|part|bit|section|box)"
                   r"|(?:part|bit|area|region) of (?:my|the) screen)\b", re.I)


def _clip(t: str) -> Intent | None:
    low = t.lower().strip(" .!?")
    if re.match(_POLITE + r"(?:clip (?:that|it|this)|save (?:that|the last \w+ (?:seconds|secs|minutes?))(?: of (?:my|the) screen)?)$", low, re.I):
        return Intent("clip", {"action": "save"})
    return None


def _screen(t: str) -> Intent | None:
    low = t.lower().strip().rstrip(".!?")
    if _AREA.search(low):
        return Intent("analyse_screen", {"question": t.strip()[:300], "target": "area"})
    thing = r"(?:error|message|warning|pop-?up|dialog|code|output|page|window|thing|crash|exception|traceback|log)"
    if re.search(rf"\bwhat(?:'s| is| does) (?:this|that) {thing}\b|\b(?:explain|read|summari[sz]e|translate|fix|help (?:me )?with) "
                 rf"(?:this|that|the) {thing}\b|\bwhat does (?:this|that|it) (?:say|mean)\b|\bwhat am i looking at\b"
                 r"|\bwhat(?:'s| is) on (?:my|the) screen\b|\b(?:look at|check|see) my screen\b|\bcan you see (?:my|the) screen\b"
                 r"|\bwhy (?:is|did) (?:this|that|it) (?:fail|crash|break|error)", low):
        target = "screen" if re.search(r"\bscreen\b", low) else "active_window"
        return Intent("analyse_screen", {"question": t.strip()[:300], "target": target})
    return None


def _dnd(t: str) -> Intent | None:
    low = t.lower().strip().rstrip(".!?")
    if not re.search(r"\b(?:do not disturb|don't disturb|dnd)\b", low):
        return None
    off = re.search(r"\b(?:off|disable|stop|end|turn off|no more)\b", low)
    return Intent("do_not_disturb", {"on": not off})


PARSERS = (_rename, _lock, _clip, _boot_theme, _stopwatch, _pomodoro, _homelab, _timer, _focus, _todo, _convert, _maths, _mic, _credits, _music, _launch, _play, _search, _phone, _health, _screen, _dnd)


def parse(text: str) -> Intent | None:
    t = " ".join(text.strip().split())
    if re.match(r"(?:please )?also (?:answer|respond) to \S+(?: too| as well)?[.!]?$", t, re.I):
        return _rename(t)  # "also" here isn't a second request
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
