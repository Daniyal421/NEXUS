"""Screen-watch sessions: spot words, skip excluded/sensitive windows, discard every screenshot, expire."""
from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

from nexus.vision.observe import Observer, matches
from tests.helpers import FakeProvider, make_services


class FakeCap:
    discarded = 0

    def __init__(self):
        self.path = "/nonexistent.png"

    def discard(self):
        FakeCap.discarded += 1


class FakePerception:
    def __init__(self, screens):
        self.screens = list(screens)

    def looks_sensitive(self, title):
        return "bank" in title.lower()

    async def capture(self, target):
        return FakeCap()

    async def ocr(self, path):
        return [{"text": self.screens.pop(0) if self.screens else ""}]


def _services(screens, window=("kitty", "build")):
    s = make_services(FakeProvider([]))
    s.perception = FakePerception(screens)

    class D:
        available = True

        async def active_window(self):
            return SimpleNamespace(app_class=window[0], title=window[1])

    s.desktop = D()
    said = []
    s.bus.subscribe("voice.say", lambda e: said.append(e.payload["text"]))
    return s, said


def test_matches_whole_words():
    assert matches("Export complete (100%)", ["export complete"]) == "export complete"
    assert matches("Doneness", ["done"]) is None


def test_session_reports_and_discards_screens():
    FakeCap.discarded = 0

    async def go():
        s, said = _services(["Rendering 40%", "Rendering 90%", "Export complete"])
        obs = Observer(s)
        await obs.start("the export", ["Export complete"], "", 10, 5)
        obs.session.interval = 0.01
        for _ in range(200):
            await asyncio.sleep(0.01)
            if said:
                break
        return said, obs.on

    said, on = asyncio.run(go())
    assert said and "Export complete" in said[0] and not on
    assert FakeCap.discarded == 3


def test_excluded_and_sensitive_windows_are_never_captured():
    async def go(window):
        s, said = _services(["Export complete"], window=window)
        obs = Observer(s)
        await obs.start("x", ["Export complete"], "", 10, 5)
        obs.session.interval = 0.01
        await asyncio.sleep(0.15)
        skipped = obs.session.skipped
        await obs.stop(quiet=True)
        return said, skipped

    for window in (("org.keepassxc.KeePassXC", "Passwords"), ("zen", "My Bank - login")):
        said, skipped = asyncio.run(go(window))
        assert not said and skipped > 0, window


def test_session_expires():
    async def go():
        s, said = _services([])
        obs = Observer(s)
        await obs.start("x", ["never"], "", 10, 5)
        obs.session.interval = 0.01
        obs.session.ends_at = time.time() + 0.05
        await asyncio.sleep(0.3)
        return said, obs.on

    said, on = asyncio.run(go())
    assert not on and said and "time ran out" in said[0]
