"""What the assistant is called: "call yourself Friday", "also answer to Jay", `nexus --rename Jarvis`.

One place changes everything that uses the name: how it introduces itself (the prompts are
rebranded when they're built), the wake word and the names it answers to, and the name in the
sidebar, the phone app and Discord. The program, its folders and its repos stay ``nexus``.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import TYPE_CHECKING, Any

from nexus.core.events import Event

if TYPE_CHECKING:
    from nexus.app.services import Services

log = logging.getLogger(__name__)

DEFAULT = "NEXUS"
# how speech recognition tends to hear "nexus" (kept when the name goes back to NEXUS)
NEXUS_SOUNDALIKES = ["nexis", "nexxus", "next us", "nexes", "nexa", "lexus"]
NAME_RE = re.compile(r"^[^\W\d_][\w' .-]{0,23}$")
LEADINS = {"hey", "ok", "okay", "yo", "hi", "oi"}


def clean(name: str) -> str:
    name = re.sub(r"\s+", " ", name.strip().strip(".,!?\"'“”")).strip()
    if not NAME_RE.match(name) or name.casefold() in LEADINS:
        raise ValueError("a name is 1–24 letters (spaces, hyphens and apostrophes are fine)")
    return name


def soundalikes(name: str) -> list[str]:
    """A few ways speech recognition commonly mishears a name (Jarvis → jervis, jarvas, javis)."""
    w = name.casefold()
    if w == DEFAULT.casefold():
        return list(NEXUS_SOUNDALIKES)
    out: list[str] = []
    swaps = [("ar", "er"), ("er", "ar"), ("i", "e"), ("e", "i"), ("y", "i"), ("i", "y"), ("o", "u"),
             ("ph", "f"), ("f", "ph"), ("c", "k"), ("k", "c"), ("x", "ks"), ("ks", "x"), ("z", "s"), ("s", "z"),
             ("ee", "i"), ("ie", "y"), ("ey", "y"), ("ay", "a")]
    for a, b in swaps:
        i = w.find(a, 1)  # the first sound is usually heard right
        if i > 0:
            out.append(w[:i] + b + w[i + len(a):])
    out.append(re.sub(r"(.)\1", r"\1", w))  # doubled letters
    if len(w) > 4 and w[-1] in "sz":
        out.append(w[:-1])                  # a dropped final s
    if " " in w:
        out.append(w.replace(" ", ""))
    elif len(w) >= 6:
        out.append(w[: len(w) // 2] + " " + w[len(w) // 2:])  # split in two ("next us")
    out = [x for x in dict.fromkeys(out) if x and x != w and len(x) >= 3]
    return out[:8]


def wake_words(name: str, also: list[str]) -> tuple[str, list[str]]:
    """The wake keyword and its aliases for this name and the extra names."""
    keyword = name.casefold()
    aliases: list[str] = []
    for n in [name, *also]:
        if n.casefold() != keyword:
            aliases.append(n.casefold())
        aliases += soundalikes(n)
    return keyword, [a for a in dict.fromkeys(aliases) if a != keyword]


def describe(s: "Services") -> str:
    g = s.config.general
    also = list(g.also_called)
    return f"I'm {g.assistant_name}" + (f"; I also answer to {_join(also)}" if also else "") + "."


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def updates_for(name: str, also: list[str]) -> dict[str, Any]:
    keyword, aliases = wake_words(name, also)
    return {"general": {"assistant_name": name, "also_called": also},
            "voice": {"wakeword": {"keyword": keyword, "aliases": aliases}}}


def plan(current: str, also: list[str], *, name: str = "", add: list[str] | None = None,
         remove: list[str] | None = None) -> tuple[str, list[str]]:
    """The new (name, extra names) after a rename / add / remove."""
    new_name = clean(name) if name else current
    names = [clean(a) for a in also]
    for a in add or []:
        names.append(clean(a))
    gone = {r.strip().casefold() for r in remove or []}
    if gone and not gone & ({n.casefold() for n in names} | {new_name.casefold()}):
        raise ValueError(f"I don't answer to {', '.join(sorted(remove or []))} anyway")
    if new_name.casefold() in gone:
        raise ValueError(f"{new_name} is my name; rename me to something else instead")
    names = [n for n in names if n.casefold() not in gone and n.casefold() != new_name.casefold()]
    seen: set[str] = set()
    names = [n for n in names if not (n.casefold() in seen or seen.add(n.casefold()))]
    return new_name, names[:8]


async def rename(s: "Services", *, name: str = "", add: list[str] | None = None,
                 remove: list[str] | None = None, also: list[str] | None = None) -> str:
    """Apply now (prompts, wake word, UI) and save to config.toml."""
    from nexus.core.config import save_user_settings

    g = s.config.general
    old = g.assistant_name
    current = list(g.also_called) if also is None else []  # also= replaces the extra names
    new_name, also = plan(g.assistant_name, current, name=name, add=[*(also or []), *(add or [])], remove=remove)
    upd = updates_for(new_name, also)
    g.assistant_name, g.also_called = new_name, also
    ww = s.config.voice.wakeword
    ww.keyword, ww.aliases = upd["voice"]["wakeword"]["keyword"], upd["voice"]["wakeword"]["aliases"]
    try:
        await asyncio.to_thread(save_user_settings, upd, s.config.paths.config_file)
    except Exception as exc:  # still renamed for this session
        log.warning("Couldn't save the name: %s", exc)
    voice = s.extras.get("voice")
    if voice is not None and hasattr(voice, "set_wake_words"):
        voice.set_wake_words(ww.keyword, ww.aliases)
    log.info("Name: %s (also %s); wake word '%s' + %d aliases", new_name, also or "-", ww.keyword, len(ww.aliases))
    await s.bus.publish(Event("assistant.renamed", {"name": new_name, "also": also, "wakeWord": ww.keyword,
                                                    "old": old}, source="naming"))
    return new_name


# ── prompts ─────────────────────────────────────────────────────────────────
_EXPANDED = re.compile(r"NEXUS(?::| \()\s*Neural EXecution & Unified System\)?")
_WORD = re.compile(r"\bNEXUS\b")


def brand(text: str, name: str, also: list[str] | tuple[str, ...] = ()) -> str:
    """The built-in prompts say NEXUS; give them the assistant's actual name."""
    if name and name != DEFAULT:
        text = _WORD.sub(name, _EXPANDED.sub(name, text))
    if also:
        text += f"\n\nYour name is {name}. The user may also call you {_join(list(also))}; all of them mean you."
    return text
