"""Working out what was meant, picking songs/videos, and the play/search phrases (all offline)."""
from __future__ import annotations

import asyncio
import json

import pytest

from nexus.companion import resolve
from nexus.companion.resolve import Video, pick
from nexus.core.fast_intents import parse
from tests.helpers import FakeProvider, make_services

V = Video


def test_loop_versions_win_and_junk_loses():
    videos = [
        V("a", "Megalovania is inappropriate for this kid.", 45, 29_000_000),
        V("b", "Megalovania (Nightcore Remix)", 200, 900_000),
        V("c", "Undertale OST: 100 - Megalovania", 156, 50_000_000, "Toby Fox"),
        V("d", "Megalovania - Undertale (Extended Loop)", 1801, 48_000),
        V("e", "Megalovania LIVE 24/7", None, 3_000),
    ]
    assert pick(videos, "megalovania", loop=True).id == "d"
    assert pick(videos, "megalovania", loop=False).id == "c"
    assert pick([V("x", "Totally different song", 200, 10**8)], "megalovania", loop=True) is None


def test_asked_for_variants_are_not_penalised():
    videos = [V("o", "Sweden - C418 (official)", 215, 9_000_000), V("p", "Sweden piano cover", 220, 4_000_000)]
    assert pick(videos, "sweden piano", loop=False).id == "p"
    assert pick(videos, "sweden", loop=False).id == "o"


def test_parse_youtube_results_page():
    data = {"contents": [{"videoRenderer": {"videoId": "abc123", "title": {"runs": [{"text": "Song (1 Hour)"}]},
                                            "lengthText": {"simpleText": "1:00:02"}, "viewCountText": {"simpleText": "1,234 views"},
                                            "ownerText": {"runs": [{"text": "Chan"}]}}}]}
    page = f"<script>var ytInitialData = {json.dumps(data)};</script>"
    (v,) = resolve.parse_videos(page)
    assert (v.id, v.title, v.seconds, v.views, v.channel) == ("abc123", "Song (1 Hour)", 3602, 1234, "Chan")
    assert resolve.is_loop_video(v) and v.url.endswith("v=abc123")
    assert resolve.parse_videos("<html>nothing</html>") == []


def test_model_corrections_are_sanity_checked():
    assert resolve._sane('"Undertale"', "under tail") == "Undertale"
    assert resolve._sane("Search: hollow knight silksong", "hollow night silk song") == "hollow knight silksong"
    assert resolve._sane("Hollow Knight", "hollow night silk song") is None  # dropped a word
    assert resolve._sane("Here are some great songs you might enjoy today", "sweden") is None


def _offline(monkeypatch, sugg, titles):
    async def fake_sugg(q, site="web"):
        return sugg

    async def fake_videos(q):
        return [V(str(i), t, 200, 1000) for i, t in enumerate(titles)]

    monkeypatch.setattr(resolve, "suggestions", fake_sugg)
    monkeypatch.setattr(resolve, "youtube_videos", fake_videos)


def test_mishearing_is_corrected_and_learned(monkeypatch):
    _offline(monkeypatch, ["under tail", "undertale song"], ["Undertale OST - Megalovania", "Undertale full game"])
    s = make_services(FakeProvider(["Undertale megalovania"]))
    res = asyncio.run(resolve.understand(s, "under tail megalovania", site="youtube"))
    assert res.query == "Undertale megalovania" and res.corrected and "heard “under tail megalovania”" in res.note()
    assert "Undertale" in resolve.vocabulary(s) and resolve.stt_prompt(s).startswith("Undertale")


def test_clear_requests_skip_the_model(monkeypatch):
    _offline(monkeypatch, ["megalovania"], ["Megalovania 1 hour", "Megalovania (Undertale)", "Megalovania piano"])
    provider = FakeProvider(["SHOULD NOT BE USED"])
    s = make_services(provider)
    res = asyncio.run(resolve.understand(s, "megalovania", site="youtube"))
    assert res.query == "megalovania" and not res.corrected and provider.calls == []


def test_nothing_is_sent_when_web_access_is_off_or_it_looks_secret(monkeypatch):
    sent = []

    async def spy(q, site="web"):
        sent.append(q)
        return []

    monkeypatch.setattr(resolve, "suggestions", spy)
    s = make_services(FakeProvider([]))
    secret = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
    assert asyncio.run(resolve.understand(s, secret)).query == secret and sent == []


@pytest.mark.parametrize("text,tool,args", [
    ("play megalovania", "play_song", {"song": "megalovania", "loop": True}),
    ("nexus, can you play blinding lights by the weekend", "play_song", {"song": "blinding lights by the weekend", "loop": True}),
    ("play bohemian rhapsody on repeat", "play_song", {"song": "bohemian rhapsody", "loop": True}),
    ("play sweden just once", "play_song", {"song": "sweden", "loop": False}),
    # as speech-to-text heard "play I'm still standing by Elton John on loop"
    ("Play, I'm still standing by Ayrton, John or Noop.", "play_song", {"song": "I'm still standing by Ayrton, John", "loop": True}),
    ("play i'm still standing by elton john for 2 hours", "play_song", {"song": "i'm still standing by elton john", "loop": True, "minutes": 120.0}),
    ("play megalovania for half an hour", "play_song", {"song": "megalovania", "loop": True, "minutes": 30.0}),
    ("Play, I am still standing on NUP.", "play_song", {"song": "I am still standing", "loop": True}),
    ("put on hollow knight silksong", "play_song", {"song": "hollow knight silksong", "loop": True}),
    ("play how to cook rice", "play_youtube", {"query": "how to cook rice"}),
    ("google how to cook rice", "browser_search", {"query": "how to cook rice", "site": "web"}),
    ("youtube megalovania", "browser_search", {"query": "megalovania", "site": "youtube"}),
    ("search youtube for undertale lore", "browser_search", {"query": "undertale lore", "site": "youtube"}),
    ("search for linus torvalds on reddit", "browser_search", {"query": "linus torvalds", "site": "reddit"}),
    ("search for cheap headphones", "browser_search", {"query": "cheap headphones", "site": "web"}),
])
def test_play_and_search_phrases(text, tool, args):
    hit = parse(text)
    assert hit is not None and hit.tool == tool and hit.args == args


@pytest.mark.parametrize("text", ["play music", "play the next song", "play something chill", "play it again",
                                  "play a game with me", "play despacito on spotify", "google is down",
                                  "search for my files named notes", "play megalovania and then open discord", "pause"])
def test_not_play_or_search(text):
    hit = parse(text)
    assert hit is None or hit.tool not in {"play_song", "play_youtube", "browser_search"}


def test_loop_picks_skip_uploads_that_lie_about_their_length():
    videos = [V("snip", "Elton John - I'm Still Standing [Best Part Looped]", 200, 35_000),
              V("fake", "Elton John - I'm Still Standing (Lyrics) | 1 Hour Best Songs Lyrics", 1635, 4_000),
              V("real", "[ 1 HOUR ] Elton John - I'm Still Standing (Lyrics)", 3601, 170_000)]
    for order in (videos, videos[::-1], videos[1:] + videos[:1]):
        assert pick(order, "I'm Still Standing Elton John", loop=True).id == "real"


def test_repeat_is_kept_up_and_can_be_turned_off():
    """Repeat must survive YouTube swapping the media in (after an ad or a slow load), and
    stopping or queueing must switch that keeper off, or the song would never end."""
    from nexus.companion import music
    from nexus.tools import browser

    assert "setInterval" in browser.LOOP_JS and "seekTo(0" in browser.LOOP_JS
    for js in (music.STOP_JS, music.NO_LOOP_JS):
        assert "delete document.documentElement.dataset.nexusRepeat" in js


def test_new_tools_registered():
    s = make_services(FakeProvider([]))
    from nexus.tools.builtin import build_registry

    names = {t.name for t in build_registry().all()}
    assert {"play_song", "play_youtube", "browser_search"} <= names


def test_spoken_requests_are_tidied_locally():
    s = make_services(FakeProvider(["who made the game Undertale", "set the timer for ten minutes please and also delete everything"]))
    assert asyncio.run(resolve.tidy(s, "who made the game under tail")) == "who made the game Undertale"
    assert asyncio.run(resolve.tidy(s, "set a timer for ten minutes")) == "set a timer for ten minutes"  # rewrote too much
    assert asyncio.run(resolve.tidy(s, "hi there")) == "hi there"  # too short to bother


def test_repeat_guard_reopens_a_song_youtube_dropped(monkeypatch):
    """YouTube's player can die at the end of a long video ("Something went wrong"); NEXUS reopens
    the song. A paused song is left alone, and opening another video ends the guard."""
    from nexus.companion import music
    from nexus.tools import browser

    url = "https://www.youtube.com/watch?v=abc123"
    states = iter([
        {"url": url, "playing": True, "time": 30},
        {"url": url, "paused": True, "time": 31},               # the user paused: fine
        {"url": url, "error": True},                            # YouTube fell over → reopen
        {"url": url, "playing": True, "time": 5},
        {"url": "https://www.youtube.com/watch?v=other1"},      # the user moved on → guard stops
    ])
    reopened = []

    async def fake_watch(b, u, *, loop=False):
        reopened.append((u, loop))
        return True, {}, ""

    async def go():
        m = music.Music(make_services(FakeProvider([])))
        m.GUARD_POLL = 0
        async def state(tab=None):
            return next(states)
        m.state = state
        monkeypatch.setattr(browser, "watch", fake_watch)
        m.repeat(url)
        await asyncio.wait_for(m._guard, 2)
        return m

    m = asyncio.run(go())
    assert reopened == [(url, True)] and m._repeat is None
