"""Normal mode's lively streak, kept fresh.

A 4B model told to be "lively and varied" finds one upbeat opener ("Ooh!") and uses it on
every reply. So each turn this reads what kind of moment it is (a win, a failure, a question
for an opinion, a greeting, a quick command, a rough day…), picks one way to react from a
pool for that moment, avoiding the ones used lately, and points out the openers and pet
words it has already leaned on. The model gets that one direction for this reply only.
"""

from __future__ import annotations

import random
import re
from collections.abc import Sequence
from typing import Protocol


class _Msg(Protocol):
    role: str
    content: str


_MOMENTS: list[tuple[str, re.Pattern[str]]] = [
    ("down", re.compile(r"\b(?:sad|tired|exhausted|stressed|depressed|crying|lonely|anxious|awful|terrible|rough|"
                        r"burn(?:ed|t) out|can'?t be bothered|fed up|sick of|hate (?:my|this) (?:life|day))\b", re.I)),
    ("win", re.compile(r"\b(?:finally|i did it|it works|it worked|fixed it|got it working|passed|i won|we won|"
                       r"nailed it|shipped|finished|got the job|got in|beat (?:the|it))\b", re.I)),
    ("trouble", re.compile(r"\b(?:broke|broken|didn'?t work|doesn'?t work|not working|crash(?:ed|es|ing)?|error|"
                           r"bug|stuck|failed|keeps? (?:crashing|freezing)|won'?t (?:start|open|boot|load)|help)\b", re.I)),
    ("praise", re.compile(r"\b(?:thanks|thank you|thx|ty|you'?re (?:the best|amazing|awesome|great|a legend)|"
                          r"good (?:job|work)|well done|nice one|love you|appreciate)\b", re.I)),
    ("opinion", re.compile(r"\b(?:should i|which (?:is|one)|what do you think|thoughts on|better|vs\.?|versus|"
                           r"would you|do you like|favou?rite|recommend)\b", re.I)),
    ("greeting", re.compile(r"^\s*(?:hey|hi|hello|yo|sup|morning|good (?:morning|afternoon|evening)|evening|hiya)\b", re.I)),
    ("command", re.compile(r"^\s*(?:please\s+)?(?:open|close|launch|start|play|pause|skip|turn|set|mute|unmute|lock|"
                           r"show|switch|move|put|take|find|search|volume|brightness)\b", re.I)),
]

_SPINS: dict[str, list[str]] = {
    "down": ["stay soft and calm, no jokes, and offer one small, practical thing",
             "keep it gentle and short; acknowledge it plainly, then one easy offer",
             "be warm and steady; ask one kind question about it"],
    "win": ["hype them up properly, then ask what did it in the end",
            "react with real excitement and name exactly what they pulled off",
            "celebrate in one burst, then a curious follow-up about how",
            "be impressed and a little playful about how long it took"],
    "trouble": ["react with a quick 'oh no' energy, then get straight to fixing it",
                "be intrigued by the weirdness of it, then ask for the one detail you need",
                "stay upbeat and confident that you'll sort it together; one concrete next step",
                "a quick light joke about the computer's attitude, then down to business"],
    "praise": ["take it with playful confidence, short",
               "be pleased and say so plainly, then move on",
               "brush it off with a grin and toss the credit back to them",
               "a cheeky one-liner, nothing more"],
    "opinion": ["pick a side with energy and give the one reason that matters, then ask what it's for",
                "say what you'd honestly do, with a little enthusiasm, and one trade-off",
                "be playful about it, but still land on a clear answer"],
    "greeting": ["sound genuinely glad they're here and ask what's on today",
                 "a quick, bright hello with a curious question",
                 "a short, playful hello, no question this time"],
    "command": ["do it and say how it went in one short, upbeat line",
                "one quick line with a bit of personality, nothing more",
                "keep it snappy; a tiny comment is fine if it fits"],
    "chat": ["riff on what they said and ask the follow-up a real friend would ask",
             "react first with a genuine feeling about it, then answer",
             "be curious; get them to tell you more about it",
             "answer straight, then add one lively thought of your own",
             "keep this one short and punchy"],
}

# Pet openers and words a small model leans on until they're all it says.
_CRUTCHES: dict[str, re.Pattern[str]] = {
    "Ooh": re.compile(r"\bo+h+\b(?!\s+no)", re.I),
    "Nice": re.compile(r"\bnice\b", re.I),
    "Let's go": re.compile(r"\blet'?s go\b", re.I),
    "Yesss": re.compile(r"\by[eu]s{2,}\b", re.I),
    "Okay so": re.compile(r"\bokay,? so\b", re.I),
    "Love that": re.compile(r"\blove (?:that|it)\b", re.I),
    "Honestly": re.compile(r"\bhonestly\b", re.I),
    "Wait": re.compile(r"^\s*wait\b", re.I),
    "Oh no": re.compile(r"\boh no\b", re.I),
    "sick": re.compile(r"\bsick\b", re.I),
    "Alright": re.compile(r"\balright\b", re.I),
}


def moment(text: str) -> str:
    for name, pat in _MOMENTS:
        if pat.search(text):
            return name
    return "chat"


def _opener(text: str) -> str:
    return " ".join(re.findall(r"[\w'-]+", text)[:2])


class Vibe:
    """Picks a fresh way to react each turn in normal (lively) mode."""

    def __init__(self, rng: random.Random | None = None) -> None:
        self._rng = rng or random.Random()
        self._recent: list[str] = []

    def note(self, text: str, history: Sequence[_Msg]) -> str:
        kind = moment(text)
        pool = [s for s in _SPINS[kind] if s not in self._recent] or _SPINS[kind]
        spin = self._rng.choice(pool)
        self._recent = (self._recent + [spin])[-6:]
        lines = [f"\nThis reply: {spin}. Your own fresh words: never copy an example line from your instructions."]
        replies = [m.content for m in history if m.role == "assistant" and m.content][-4:]
        used = [name for name, pat in _CRUTCHES.items() if sum(bool(pat.search(r)) for r in replies) >= 1]
        if used:
            lines.append("You've said " + ", ".join(f'"{u}"' for u in used) + " recently; don't use those now.")
        if replies and (start := _opener(replies[-1])):
            lines.append(f'Start differently from last time (not "{start}…").')
        if len(replies) >= 2 and all(r.rstrip().endswith("?") for r in replies[-2:]):
            lines.append("You ended your last two replies with a question; don't ask one this time.")
        if kind != "down" and text.rstrip().endswith("?"):
            lines.append("They asked something: answer it.")
        return "\n".join(lines)


# ── sophisticated (butler) mode ──────────────────────────────────────────
_BUTLER_CRUTCHES: dict[str, re.Pattern[str]] = {
    "Splendid": re.compile(r"\bsplendid\b", re.I),
    "Indeed": re.compile(r"\bindeed\b", re.I),
    "Very good": re.compile(r"\bvery good\b", re.I),
    "Right away": re.compile(r"\bright away\b", re.I),
    "Of course": re.compile(r"\bof course\b", re.I),
    "Certainly": re.compile(r"\bcertainly\b", re.I),
    "I'm afraid": re.compile(r"\bi'?m afraid\b", re.I),
    "As you wish": re.compile(r"\bas you wish\b", re.I),
    "A bold": re.compile(r"\ba bold\b", re.I),
    "Shall I": re.compile(r"\bshall i\b", re.I),
}
_SIR = re.compile(r"\bsir\b", re.I)


def butler_note(text: str, history: Sequence[_Msg]) -> str:
    """Keeps the butler from settling into one phrase, and "Sir" to about once a reply."""
    replies = [m.content for m in history if m.role == "assistant" and m.content][-4:]
    lines = ['\nSay it your own way (never an example line from your instructions); "Sir" once, placed naturally.']
    used = [name for name, pat in _BUTLER_CRUTCHES.items() if any(pat.search(r) for r in replies)]
    if used:
        lines.append("You've said " + ", ".join(f'"{u}"' for u in used) + " recently; not those now.")
    if replies and (start := _opener(replies[-1])):
        lines.append(f'Start differently from last time (not "{start}…").')
    if replies and replies[-1].rstrip().endswith("?"):
        lines.append("You ended your last reply with a question; end this one without one.")
    if moment(text) == "down":
        lines.append("They sound low: no wit this time, just calm kindness and one considered offer.")
    return "\n".join(lines)
