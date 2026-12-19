import random
from dataclasses import dataclass

import pytest

from nexus.companion.tsundere import Tsundere, compliment_kind


@dataclass
class M:
    role: str
    content: str


@pytest.mark.parametrize("text,kind", [
    ("you're so cute", "looks"), ("ur adorable nexus", "looks"), ("your voice is cute", "looks"),
    ("good job nexus", "skill"), ("you're the best", "skill"), ("wow you're actually smart", "skill"),
    ("proud of you", "skill"), ("thank you so much", "thanks"), ("tysm", "thanks"),
    ("i missed you", "affection"), ("love you nexus", "affection"), ("*pats your head*", "pat"),
])
def test_detects_compliments(text, kind):
    assert compliment_kind(text) == kind


@pytest.mark.parametrize("text", [
    "open firefox", "is my wifi working?", "play cute music", "thanks", "what's the best distro",
    "i'm so tired, you're the best though", "make the icons cute", "",
])
def test_ignores_non_compliments(text):
    assert compliment_kind(text) is None


def test_plain_request_gets_no_note():
    assert Tsundere().note("open my downloads", []) == ""


def test_reactions_rotate():
    t = Tsundere(random.Random(1))
    notes = set()
    for _ in range(4):
        n = t.note("you're cute", [])
        notes.add(n.split("This time, ", 1)[-1].split(".")[0])
    assert len(notes) >= 3  # never the same direction twice in the recent window


def test_streak_escalates():
    t = Tsundere(random.Random(0))
    one = [M("user", "you're cute"), M("assistant", "Eh?! I'm not cute.")]
    assert "second compliment in a row" in t.note("good job", one)
    many = one + [M("user", "so cute"), M("assistant", "Stop it.")]
    assert "3 in a row" in t.note("you're adorable", many)
    broken = [M("user", "you're cute"), M("assistant", "Eh?!"), M("user", "open firefox"), M("assistant", "Firefox is up.")]
    note = t.note("thank you so much", broken)
    assert "in a row" not in note


def test_bans_used_crutches_and_opener():
    hist = [M("user", "you're cute"), M("assistant", "Eh?! It's not like I'm trying to be. Hmph.")]
    note = Tsundere(random.Random(3)).note("you're amazing", hist)
    assert '"it\'s not like"' in note and '"hmph"' in note
    assert 'Don\'t start the way you did last time ("Eh?!' in note


def test_only_in_cute_mode(monkeypatch):
    import inspect
    from nexus.core import orchestrator
    src = inspect.getsource(orchestrator)
    assert 'personality == "femboy"' in src and "self._tsundere.note(text, history)" in src


def _tame(sentences, previous=""):
    from nexus.companion.tsundere import CuteTamer
    t = CuteTamer(previous)
    return "".join(t.filter(s, start=i == 0) for i, s in enumerate(sentences))


def test_tamer_rations_tics():
    out = _tame(["I-it's not t-that! ", "U-um… s-stop, *blushes* you're not c-cute! ", "*pouts* W-what now? nya~"])
    assert out.count("-") - out.count("—") <= 1  # one stammer
    assert out.count("*") == 2  # one action
    assert out.count("nya") == 1


def test_tamer_no_nya_twice_in_a_row():
    assert "nya" not in _tame(["Mhm, connected and happy, nya."], previous="Okay, nya~").lower()
    assert _tame(["Mhm, connected and happy, nya."], previous="Okay.") == "Mhm, connected and happy, nya."


def test_tamer_leaves_plain_text_alone():
    assert _tame(["Downloads is open. ", "Want anything else?"]) == "Downloads is open. Want anything else?"


def test_tamer_nya_skips_two_replies():
    from nexus.companion.tsundere import CuteTamer
    assert "nya" not in CuteTamer("Okay.", "Sure, nya~").filter("Done, nya.", start=True)
    assert "nya" in CuteTamer("Okay.", "Sure.").filter("Done, nya.", start=True)
