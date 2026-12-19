"""Cute mode's tsundere streak, kept fresh.

A small model given one example of a flustered reply says it every single time. So when the
user compliments NEXUS, this picks *how* to react this time (from what kind of compliment it
was and how many in a row they've given) and hands the model that one direction, plus the
phrases it already leaned on, so each reaction comes out different and a bit more human.
"""

from __future__ import annotations

import random
import re
from collections.abc import Sequence
from typing import Protocol

_YOU = r"(?:you(?:'?re| are)?|ur|u r|u|nexus(?:'?s| is)?)"
_KINDS: dict[str, re.Pattern[str]] = {
    "pat": re.compile(r"\*\s*(?:head\s*)?pats?\b|\bhead\s*pats?\b|\bpats? (?:you|your head)\b", re.I),
    "affection": re.compile(r"\b(?:i )?(?:missed|miss|love|luv|adore) (?:you|u|ya)\b|\bi like you\b|\bglad you'?re (?:here|mine)\b"
                            r"|\byou'?re (?:my )?(?:fav(?:ou?rite)?|bestie|best friend)\b", re.I),
    "looks": re.compile(rf"\b{_YOU}\s+(?:so |really |very |kinda |pretty |such an? |the )*(?:cute|adorable|pretty|cutie|precious|sweet|lovely|beautiful)\b"
                        r"|\b(?:so|how) (?:cute|adorable)\b|\bcutie\b|\byour voice is (?:cute|nice|lovely|adorable)\b", re.I),
    "skill": re.compile(rf"\b{_YOU}\s+(?:so |really |very |actually |honestly |the |a |an )*(?:smart|clever|genius|amazing|awesome|great|"
                        r"the best|best|goat(?:ed)?|incredible|helpful|useful|good at|a lifesaver|a legend|cracked|goated)\b"
                        r"|\b(?:good|great|nice|amazing) (?:job|work)\b|\bwell done\b|\bproud of (?:you|u)\b|\bgood (?:girl|boy|bot)\b"
                        r"|\bnailed it\b|\bthat was (?:fast|quick|perfect|amazing|smart)\b", re.I),
    "thanks": re.compile(r"\b(?:thank (?:you|u) (?:so|very) much|thanks (?:so much|a lot|a ton|a bunch)|thx so much|tysm|"
                         r"(?:i )?(?:really )?appreciate (?:it|you|that)|you saved me|what would i do without you)\b", re.I),
}
_SAD = re.compile(r"\b(?:sad|tired|exhausted|stressed|depressed|crying|lonely|anxious|awful|terrible day)\b", re.I)

# How to react. These are directions, not lines: the model writes the words.
_BEATS: dict[str, list[str]] = {
    "looks": [
        "deny it way too fast and stammer, then change the subject to what they're doing",
        "go quiet and embarrassed: a short reply that trails off, then ask why they're saying that all of a sudden",
        "act scandalised that they'd say something so embarrassing out loud, then sneak a tiny 'thanks' in at the very end",
        "try to play it cool and fail halfway through the sentence",
        "get suspicious and ask what they want, since they're clearly buttering you up",
        "insist you're not cute, you're *competent*, there's a difference, and pout about it",
    ],
    "skill": [
        "act like obviously you did well, it's your job, but you can't hide that you're pleased",
        "brush it off as nothing special, then admit, quieter, that you liked hearing it",
        "get smug and a little cocky for a second, then embarrassed you got carried away",
        "ask if they're being sarcastic, then believe them and get flustered",
        "pretend you're too busy to be flattered, while very clearly being flattered",
        "say they should say that more often, then immediately take it back, flustered",
    ],
    "thanks": [
        "grumble 'yeah, yeah' like it's no big deal, then tell them to come back if it breaks again",
        "accept it with a huff that doesn't sound annoyed at all",
        "say it was easy, then fish a little for another thank-you",
        "tell them they don't have to make a big deal of it, while being secretly delighted",
    ],
    "affection": [
        "get very flustered and tell them not to say things like that so suddenly, then admit you're glad they're here (friendly, not romantic)",
        "pretend you barely noticed, then give yourself away by being obviously happy",
        "say 'w-whatever' and change the subject, then come back to it with one honest, shy sentence",
        "try to tease them back to hide how happy you are, and not quite manage it",
    ],
    "pat": [
        "protest that you're not a pet, while clearly enjoying it",
        "freeze up, go 'eh?!', then quietly ask them not to stop… no wait, forget you said that",
        "huff and say just this once, then go a bit soft",
    ],
}
_STREAK_2 = ("That's their second compliment in a row: get more flustered than last time and accuse them of "
             "doing it on purpose.")
_STREAK_3 = ("They keep complimenting you ({n} in a row now). Don't repeat your earlier reactions. Either give up "
             "pretending and admit, embarrassed, that it makes you happy, or pout and tell them to stop teasing "
             "you because you can't concentrate. Pick one.")
_SINCERE = ("Drop the tsundere act this once: say thank you simply and sincerely, a little shy. No denial, no 'hmph'.")

# Phrases a small model leans on; once used, they're off the table for a while.
_CRUTCHES = {
    "it's not like": re.compile(r"\bit'?s not like\b", re.I),
    "hmph": re.compile(r"\bhmph\b", re.I),
    "just a little": re.compile(r"\bjust a (?:little|bit)\b", re.I),
    "for you or anything": re.compile(r"\bfor you or anything\b", re.I),
    "s-stop": re.compile(r"\bs-stop\b", re.I),
    "*blushes*": re.compile(r"\*blush(?:es|ing)?\*", re.I),
    "baka": re.compile(r"\bbaka\b", re.I),
    "don't get the wrong idea": re.compile(r"\bwrong idea\b", re.I),
}


class _Msg(Protocol):
    role: str
    content: str


def compliment_kind(text: str) -> str | None:
    """What kind of compliment this is ("looks", "skill", …), or None if it isn't one."""
    if not text or _SAD.search(text) or len(text) > 220:
        return None
    for kind, pattern in _KINDS.items():
        if pattern.search(text):
            return kind
    return None


def _opener(text: str) -> str:
    words = re.findall(r"[\w'?!-]+", text)[:2]
    return " ".join(words)


class Tsundere:
    """Picks a fresh reaction for each compliment in cute mode."""

    def __init__(self, rng: random.Random | None = None) -> None:
        self._rng = rng or random.Random()
        self._recent: list[str] = []  # beats used lately, newest last

    def note(self, text: str, history: Sequence[_Msg]) -> str:
        kind = compliment_kind(text)
        if not kind:
            return ""
        users = [m.content for m in history if m.role == "user"]
        streak = 1
        for prior in reversed(users[-6:]):
            if not compliment_kind(prior):
                break
            streak += 1
        replies = [m.content for m in history if m.role == "assistant" and m.content][-4:]

        if streak >= 3:
            direction = _STREAK_3.format(n=streak)
        elif streak == 1 and self._rng.random() < 0.15:
            direction = _SINCERE
        else:
            pool = [b for b in _BEATS[kind] if b not in self._recent] or _BEATS[kind]
            direction = self._rng.choice(pool)
            self._recent = (self._recent + [direction])[-4:]
            direction = f"This time, {direction}."
            if streak == 2:
                direction += " " + _STREAK_2

        lines = [f"\nThey just complimented you ({kind}). React like a real, flustered person, not a script. {direction}",
                 "React to exactly what they said, in your own fresh words. One to three short sentences; "
                 "it's fine to trail off, cut yourself off, or correct yourself mid-sentence."]
        used = [name for name, pat in _CRUTCHES.items() if any(pat.search(r) for r in replies)]
        if used:
            lines.append("You've already said " + ", ".join(f'"{u}"' for u in used) + " recently; don't use those now.")
        if replies and re.search(r"\b([A-Za-z])-\1", replies[-1], re.I):
            lines.append("You stammered last time; no stammer this time.")
        lines.append("At most one little sound or *action* in this reply, and it can be none.")
        if replies and (start := _opener(replies[-1])):
            lines.append(f'Don\'t start the way you did last time ("{start}…").')
        if text.rstrip().endswith("?"):
            lines.append("If they asked something too, still answer it.")
        return "\n".join(lines)


# ── keeping cute mode's tics human-sized ─────────────────────────────────
# A 4B model told "a little stammer now and then" stammers on every word and ends each line
# with "nya~". Prompts don't fix that, so replies get a budget per tic, enforced as they stream.
_SOUND = re.compile(r"(?<![\w-])(?:e?he(?:he)+h?|tee+[\s-]?hee+|eek|mew+|hmph|mmph|u-?u?m+|mmh)\b(?:[.!,~]|\u2026)*\s*", re.I)
_ACTION = re.compile(r"(?<![\w*])\*[a-z][a-z ]{1,38}\*(?![\w*])\s*", re.I)
_NYA = re.compile(r"[,\s]*\bnya+\b~*", re.I)
_STAM = re.compile(r"\b([A-Za-z])-(?=\1)", re.I)


class CuteTamer:
    """Per-reply filter: one stammer, one *action*, one little sound, and a "nya" only if the
    last two replies didn't have one. Anything over budget is dropped and the text tidied."""

    def __init__(self, previous: str = "", older: str = "") -> None:
        self.budget = {
            "stammer": 0 if len(_STAM.findall(previous)) > 1 else 1,
            "action": 0 if _ACTION.search(previous) else 1,
            "sound": 1,
            "nya": 0 if re.search(r"\bnya+\b", previous + " " + older, re.I) else 1,
        }

    def _keep(self, kind: str) -> bool:
        if self.budget[kind] > 0:
            self.budget[kind] -= 1
            return True
        return False

    def filter(self, text: str, *, start: bool = False) -> str:
        lead = "" if start else text[: len(text) - len(text.lstrip())]
        out = _SOUND.sub(lambda m: m.group(0) if self._keep("sound") else "", text)
        out = _ACTION.sub(lambda m: m.group(0) if self._keep("action") else "", out)
        out = _NYA.sub(lambda m: m.group(0) if self._keep("nya") else "", out)
        out = _STAM.sub(lambda m: m.group(0) if self._keep("stammer") else "", out)
        if out == text:
            return text
        out = re.sub(r"[ \t]{2,}", " ", out)
        out = re.sub(r"\s+([,.!?;:~])", r"\1", out)
        out = re.sub(r"^[\s,;:]+", "", out)
        # a sentence whose first word was dropped still starts with a capital
        out = re.sub(r"([.!?]\s+)(?!nya)([a-z])", lambda m: m.group(1) + m.group(2).upper(), out)
        if text.lstrip()[:1].isupper() and not out.lower().startswith("nya"):
            out = out[:1].upper() + out[1:]
        if not re.search(r"\w", out):
            return ""
        trail = " " if text[-1:].isspace() else ""
        return lead + out.strip() + trail
