"""Blocked-nose speech (voice.blocked_nose) and opening apps by name."""
from nexus.voice import nasal

LEX = frozenset("lock my by computer open sober switch to cute mode bode turn on do not disturb the microphone "
                "set a timer for ten minutes play some music".split())


def test_repair_only_changes_non_words(monkeypatch):
    monkeypatch.setattr(nasal, "lexicon", lambda: LEX)
    assert nasal.repair("Lock by cobputer") == "Lock by computer"      # "by" is a real word: kept here
    assert nasal.repair("Oped Sober.") == "Open Sober."
    assert nasal.repair("Bute the bicrophode") == "Bute the microphone"  # unknown word with no fix stays
    assert nasal.repair("Prisb Launcher", {"prism"}) == "Prism Launcher"


def test_repair_does_nothing_without_a_word_list(monkeypatch):
    monkeypatch.setattr(nasal, "lexicon", lambda: frozenset())
    assert nasal.repair("Lock by cobputer") == "Lock by cobputer"


def test_command_swap():
    assert nasal.command_swap("Lock by computer") == "Lock my computer"
    assert nasal.command_swap("Turn od do dot disturb") == "Turn on do not disturb"
    assert nasal.command_swap("Switch to cute bode") == "Switch to cute mode"
    assert nasal.command_swap("Set a tiber for ted bidutes") == "Set a timer for ten minutes"


def test_wake_word_through_a_blocked_nose():
    assert "dexus" in nasal.wake_aliases(["nexus", "lexus"])


class Apps:
    def __init__(self, names):
        self.names = names

    def best(self, q):
        from types import SimpleNamespace
        q = q.casefold()
        for n in self.names:
            if q == n.casefold():
                return SimpleNamespace(name=n), 1.0
            if q.startswith(n.casefold()):
                return SimpleNamespace(name=n), 0.85
        return None, 0.0


def test_open_app_fast_path(monkeypatch):
    from nexus.core import fast_intents as F

    monkeypatch.setattr(F, "_APPS", Apps(["Sober", "Steam"]))
    monkeypatch.setattr(F, "_game", lambda what: None)
    assert F.parse("open sober").args == {"application": "Sober"}
    assert F.parse("can you launch sobering").args == {"application": "Sober"}
    assert F.parse("open steam").tool == "open_application"
    assert F.parse("open the door") is None
    assert F.parse("open google.com") is None
    assert F.parse("open spotify") is None   # not installed: the model handles it


def test_lock_my_computer_even_when_misheard():
    from nexus.core import fast_intents as F

    for said in ("lock my computer", "Knock my computer.", "clock the screen", "can you lock my pc", "Locked my computer."):
        assert F.parse(said).tool == "lock_screen", said
    for other in ("knock knock", "who is knocking on my door", "lock in", "look at my computer screen and tell me"):
        hit = F.parse(other)
        assert hit is None or hit.tool != "lock_screen", other


def test_sync_boot_theme_phrases():
    from nexus.core import fast_intents as F

    for said in ("sync my login screen", "Nexus, update the boot menu and login screen.", "match the grub theme to my wallpaper",
                 "can you recolor the login screen", "refresh the sddm theme please", "sync the boot menu with my new wallpaper"):
        hit = F.parse(said)
        assert hit is not None and hit.tool == "sync_boot_theme", said
    for other in ("update my system", "sync my files", "what does the login screen look like", "lock the screen"):
        hit = F.parse(other)
        assert hit is None or hit.tool != "sync_boot_theme", other
