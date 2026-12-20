"""Understanding speech through a blocked nose (voice.blocked_nose).

With a blocked nose, air can't get out through the nose, so the nasal sounds come out as
their mouth-only twins: m like b, n like d, ng like g. Speech recognition then writes down
exactly that ("lock by cobputer", "turn od do dot disturb"), and a bigger recognition model
doesn't help: it only writes it down more faithfully. So NEXUS undoes the swap afterwards:

* ``repair``: a word that isn't English but becomes English with b→m, d→n or g→ng swapped
  back is replaced ("cobputer" → "computer"). Real words are left alone.
* ``command_swap``: for recognising commands only, also real words that are one swap away
  from a command word ("by" → "my", "dot" → "not", "od" → "on").
* ``wake_aliases``: "Nexus" said this way ("Dexus") still wakes NEXUS.

Everything else (names, "Tabaro" for "tomorrow") is left to the local model, which is told
about the pattern (see ``HINT``). All local; nothing leaves the machine.
"""
from __future__ import annotations

import itertools
import json
import re
from functools import lru_cache
from pathlib import Path

HINT = ("The speaker has a blocked nose, so speech recognition hears their m as b, n as d and ng as g. "
        "Words that look odd are usually nasal words heard that way: \"by\" = my, \"bode\"/\"bold\" = mode, "
        "\"od\"/\"odd\" = on, \"dot\" = not, \"Ted\" = ten, \"bidutes\"/\"dudes\" = minutes, "
        "\"rebid\"/\"rebide\" = remind, \"Ta Baro\"/\"tobarrow\" = tomorrow, \"oped\"/\"uphead\" = open, "
        "\"Dexus\" = Nexus. Undo that where it makes the sentence make sense.")

# Kitten TTS ships the CMU pronouncing dictionary (~125k English words); NEXUS downloads it
# with the voice. Without it, repair() changes nothing (command_swap still works).
LEXICON_PATHS = (
    Path("~/.local/share/nexus/voices/kitten-tts-2-mini/g2p/cmu_misaki_us.json"),
    Path("/usr/share/dict/words"),
)

# Words NEXUS's commands are built from that contain a nasal sound.
COMMAND_WORDS = frozenset("""
my me mine mute unmute mode music minute minutes mom mum morning night tonight noon nine seven eleven ten
one open on not now next name remind reminder timer time turn screen computer volume microphone mic camera
note notes phone window windows monitor minecraft steam spotify prism launcher nexus normal moment more
mail email message send find done can cancel alarm meeting calendar tomorrow monday sunday wednesday
in into and any song songs then when change channel down min mins
""".split())

# Heard forms the swap rules can't reach (vowels shift too).
HEARD_AS = {"uphead": "open", "ophead": "open", "oped": "open", "opid": "open", "rebid": "remind",
            "rebide": "remind", "rebide's": "reminds", "tobarrow": "tomorrow", "tabaro": "tomorrow"}

_WORD = re.compile(r"[A-Za-z][A-Za-z'-]*")
_SWAPS = {"b": "m", "d": "n", "g": "ng"}


@lru_cache(maxsize=1)
def lexicon() -> frozenset[str]:
    for p in LEXICON_PATHS:
        path = p.expanduser()
        try:
            if path.suffix == ".json":
                return frozenset(k.casefold() for k in json.loads(path.read_text()))
            return frozenset(w.strip().casefold() for w in path.read_text().splitlines() if w.strip())
        except (OSError, ValueError):
            continue
    return frozenset()


def variants(word: str, max_swaps: int = 2) -> list[tuple[str, int]]:
    """`word` with up to `max_swaps` of its b/d/g turned back into m/n/ng (fewest first)."""
    w = word.casefold()
    spots = [i for i, ch in enumerate(w) if ch in _SWAPS and not (ch == "g" and i > 0 and w[i - 1] == "n")]
    out: list[tuple[str, int]] = []
    for k in range(1, min(max_swaps, len(spots)) + 1):
        for combo in itertools.combinations(spots, k):
            chars = list(w)
            for i in combo:
                chars[i] = _SWAPS[chars[i]]
            out.append(("".join(chars), k))
    return out


def _keep_case(original: str, new: str) -> str:
    if original.isupper() and len(original) > 1:
        return new.upper()
    return new[:1].upper() + new[1:] if original[:1].isupper() else new


def repair(text: str, known: frozenset[str] | set[str] = frozenset()) -> str:
    """Swap nasal sounds back in words that aren't words until you do. `known`: extra names
    (installed apps, words NEXUS has learned) that count as words."""
    lex = lexicon()
    if not lex:
        return text
    known_l = {k.casefold() for k in known}

    def fix(m: re.Match[str]) -> str:
        token = m.group(0)
        w = token.casefold()
        compact = w.replace("-", "")
        if len(compact) < 3 or w in lex or compact in lex or w in known_l or compact in known_l:
            return token
        hits = [(n, v not in known_l, v) for v, n in variants(compact) if v in lex or v in known_l]
        if not hits:
            return token
        return _keep_case(token, min(hits)[2])

    return _WORD.sub(fix, text)


def command_swap(text: str) -> str:
    """For recognising commands: also real words one swap away from a command word."""
    def fix(m: re.Match[str]) -> str:
        token = m.group(0)
        w = token.casefold().replace("-", "")
        if w in COMMAND_WORDS:
            return token
        if w in HEARD_AS:
            return _keep_case(token, HEARD_AS[w])
        single = re.sub(r"(.)\1", r"\1", w)  # "odd" → "od", "butte" → "bute"
        for form in dict.fromkeys((w, single, single.rstrip("e"))):
            for v, _n in variants(form):
                if v in COMMAND_WORDS:
                    return _keep_case(token, v)
        return token

    return _WORD.sub(fix, text)


def wake_aliases(words: list[str]) -> list[str]:
    """How the wake word (and its aliases) sound through a blocked nose: Nexus → Dexus."""
    out: list[str] = []
    for word in words:
        w = word.casefold()
        blocked = w.replace("ng", "g").replace("m", "b").replace("n", "d")
        if blocked != w:
            out.append(blocked)
    return list(dict.fromkeys(out))
