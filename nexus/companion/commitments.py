"""Notices promises you make in passing ("I'll send Alex the draft tomorrow") so NEXUS can offer,
once, to remind you. Nothing is saved unless you say yes: the offer is just a question at the end of
the reply, and saying yes goes through the normal set_reminder tool."""
from __future__ import annotations

import re

_WHEN = (r"(?:tomorrow(?: morning| afternoon| evening| night)?|tonight|later today|this (?:morning|afternoon|evening|weekend)"
         r"|on (?:mon|tues|wednes|thurs|fri|satur|sun)day|(?:next|this) (?:week|month|mon|tues|wednes|thurs|fri|satur|sun)\w*"
         r"|by (?:the )?(?:end of (?:the )?(?:day|week|month)|tomorrow|friday|monday|\w+day)|in (?:a|an|\d+|two|three) (?:hours?|days?|weeks?)"
         r"|at \d{1,2}(?::\d\d)?\s*(?:am|pm)?|before (?:the )?(?:meeting|weekend|friday|monday))")
_PROMISE = re.compile(
    r"\b(?:i(?:'ll| will| need to| have to| gotta| must| promised to| should)|i'm going to|remind me to)\s+"
    r"(?!be\b|go to (?:bed|sleep)\b|sleep\b|think\b|see\b|try\b|just\b|probably\b|maybe\b)"
    rf"(?P<what>[^.?!]{{3,90}}?)\s*\b(?P<when>{_WHEN})\b",
    re.I,
)
_ALREADY = re.compile(r"\b(remind|reminder|set a timer|add (?:it|that) to)\b", re.I)


def detect(text: str) -> dict[str, str] | None:
    """{'what': 'send Alex the draft', 'when': 'tomorrow'} for a commitment with a time, else None."""
    if _ALREADY.search(text) or text.rstrip().endswith("?"):
        return None  # they're already asking for a reminder, or asking a question
    m = _PROMISE.search(text)
    if not m:
        return None
    what = re.sub(r"\s+", " ", m.group("what")).strip(" ,")
    if len(what.split()) < 2:
        return None
    return {"what": what, "when": m.group("when").strip()}


def offer(found: dict[str, str]) -> str:
    return f"Shall I remind you to {found['what']} {found['when']}?"
