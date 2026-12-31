"""Songs play through mpv, so they must work on machines without the controlled browser (Zen)."""
from types import SimpleNamespace

import pytest

from nexus.companion import mpv
from nexus.core import fast_intents
from nexus.tools.browser import PlaySong, PlayYouTube
from nexus.tools.music_tools import MusicControl, QueueSong


def _services():
    return SimpleNamespace(browser=None, extras={}, config=SimpleNamespace(browser=SimpleNamespace(music_player="auto")))


@pytest.mark.parametrize("tool", [PlaySong, QueueSong, MusicControl])
def test_song_tools_need_mpv_or_the_browser(monkeypatch, tool):
    monkeypatch.setattr(mpv, "available", lambda: True)
    assert tool().available(_services())[0]
    monkeypatch.setattr(mpv, "available", lambda: False)
    assert not tool().available(_services())[0]


def test_videos_still_need_the_browser(monkeypatch):
    monkeypatch.setattr(mpv, "available", lambda: True)
    assert not PlayYouTube().available(_services())[0]


@pytest.mark.parametrize("said", ["Next is play Starboy by the weekend.", "Play Starboy by the weekend on YouTube please"])
def test_play_requests_as_heard(said):
    intent = fast_intents.parse(said)
    assert intent.tool == "play_song" and intent.args["song"] == "Starboy by the weekend"


def test_next_is_alone_is_not_a_song():
    assert fast_intents.parse("Next is lunch") is None
