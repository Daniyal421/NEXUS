"""Games, music queue helpers, phone, health, screen and do-not-disturb phrases, browser profile (offline)."""
from __future__ import annotations

import asyncio
import io
import json
import zipfile
from pathlib import Path

import pytest

from nexus.companion import music
from nexus.core.fast_intents import parse
from nexus.desktop import browser as zen
from nexus.desktop import games


# ── games ────────────────────────────────────────────────────────────────
def _fake_home(tmp: Path) -> Path:
    steam = tmp / ".local/share/Steam/steamapps"
    steam.mkdir(parents=True)
    (steam / "appmanifest_1.acf").write_text('"AppState"\n{\n "appid" "367520"\n "name" "Hollow Knight"\n}')
    (steam / "appmanifest_2.acf").write_text('"AppState"\n{\n "appid" "1493710"\n "name" "Proton Experimental"\n}')
    roms = tmp / "roms"
    roms.mkdir()
    for f in ["Super Smash Bros Ultimate[01006A800016E000][US][v0].nsp",
              "Super Smash Bros Ultimate [01006A800016E800][v2031616][UPD].nsp",
              "Super Smash Bros Ultimate Challenger Pack 5[01006A800016F006][v131072].nsp",
              "The Legend of Zelda Breath of the Wild [01007EF00011E000].xci"]:
        (roms / f).write_bytes(b"")
    (tmp / ".config/eden").mkdir(parents=True)
    (tmp / ".config/eden/qt-config.ini").write_text(
        f"Paths\\gamedirs\\1\\path=SDMC\nPaths\\gamedirs\\2\\path={roms}\nPaths\\gamedirs\\2\\deep_scan=false\n")
    inst = tmp / ".local/share/PrismLauncher/instances/Horror Pack(1)"
    inst.mkdir(parents=True)
    (inst / "instance.cfg").write_text("InstanceType=OneSix\nname=Horrorland 2 - Classic Horror (with Quests)\n")
    return tmp


def test_games_are_found_without_updates_dlc_or_tools(tmp_path, monkeypatch):
    home = _fake_home(tmp_path)
    monkeypatch.setattr(games.shutil, "which", lambda name: f"/usr/bin/{name}")
    found = games.steam_games(home) + games.switch_games(home) + games.minecraft_instances(home)
    names = [g.name for g in found]
    assert "Hollow Knight" in names and "Proton Experimental" not in names
    assert names.count("Super Smash Bros Ultimate") == 1  # the update and the DLC aren't separate games
    assert not any("Challenger Pack" in n for n in names)
    assert "The Legend of Zelda Breath of the Wild" in names
    horror = next(g for g in found if "Horrorland" in g.name)
    assert horror.argv[-2:] == ["-l", "Horror Pack(1)"]
    hk = next(g for g in found if g.name == "Hollow Knight")
    assert hk.argv == ["steam", "steam://rungameid/367520"]


@pytest.mark.parametrize("said,expected", [
    ("smash", "Super Smash Bros Ultimate"), ("smash brothers", "Super Smash Bros Ultimate"),
    ("ssbu", "Super Smash Bros Ultimate"), ("botw", "The Legend of Zelda Breath of the Wild"),
    ("zelda", "The Legend of Zelda Breath of the Wild"), ("horrorland", "Minecraft: Horrorland 2 - Classic Horror (with Quests)"),
    ("hollow night", "Hollow Knight"),
])
def test_game_names_match_what_people_say(tmp_path, monkeypatch, said, expected):
    home = _fake_home(tmp_path)
    monkeypatch.setattr(games.shutil, "which", lambda name: f"/usr/bin/{name}")
    pool = games.steam_games(home) + games.switch_games(home) + games.minecraft_instances(home)
    best, score, _ = games.match(said, pool)
    assert best.name == expected and score >= 0.85


def test_songs_dont_match_games(tmp_path, monkeypatch):
    home = _fake_home(tmp_path)
    monkeypatch.setattr(games.shutil, "which", lambda name: f"/usr/bin/{name}")
    pool = games.steam_games(home) + games.switch_games(home) + games.minecraft_instances(home)
    for song in ["megalovania", "bad apple", "blinding lights", "sweden"]:
        assert games.match(song, pool)[1] < 0.85, song


# ── phrases ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("text,tool,args", [
    ("skip", "music", {"action": "skip"}),
    ("next song", "music", {"action": "skip"}),
    ("play something like this", "music", {"action": "similar"}),
    ("pause the music", "music", {"action": "pause"}),
    ("stop the music", "music", {"action": "stop"}),
    ("stop playing", "music", {"action": "stop"}),
    ("its still playing stop playing it", "music", {"action": "stop"}),
    ("turn the music off", "music", {"action": "stop"}),
    ("pause it", "music", {"action": "pause"}),
    ("keep playing", "music", {"action": "resume"}),
    ("what's in the queue", "music", {"action": "show_queue"}),
    ("what song is this?", "now_playing", {}),
    ("queue megalovania", "queue_song", {"song": "megalovania"}),
    ("play undertale next", "queue_song", {"song": "undertale"}),
    ("ring my phone", "phone", {"action": "ring"}),
    ("where's my phone?", "phone", {"action": "ring"}),
    ("send this to my phone", "phone", {"action": "clipboard"}),
    ("read my last text", "phone_messages", {}),
    ("how's my laptop doing", "laptop_health", {}),
    ("is my laptop overheating", "laptop_health", {}),
    ("turn on do not disturb", "do_not_disturb", {"on": True}),
    ("turn off dnd", "do_not_disturb", {"on": False}),
])
def test_new_phrases(text, tool, args):
    hit = parse(text)
    assert hit is not None and hit.tool == tool and hit.args == args


def test_made_up_playback_claims_are_caught():
    from nexus.core.orchestrator import _ACTION_CLAIM
    for claim in ["Playback stopped, Sir.", "The playlist is paused, Sir.", "The audio is now silent, as requested.",
                  "I've paused it for you."]:
        assert _ACTION_CLAIM.search(claim), claim
    for fine in ["It's 11:35 p.m., Sir.", "I can't stop it, Sir."]:
        assert not _ACTION_CLAIM.search(fine), fine


def test_screen_phrases_pick_the_window_or_the_screen():
    assert parse("what's this error?").args["target"] == "active_window"
    assert parse("what's on my screen").args["target"] == "screen"


@pytest.mark.parametrize("text", ["add milk to my todo list", "explain this concept", "play it again", "what's the weather",
                                  "open firefox", "add bad apple", "don't stop playing", "stop playing games",
                                  "turn it off", "stop talking"])
def test_new_parsers_leave_other_things_alone(text):
    hit = parse(text)
    assert hit is None or hit.tool not in {"music", "queue_song", "launch_game", "analyse_screen", "phone"}


def test_play_launches_an_installed_game(monkeypatch):
    fake = games.Game("Super Smash Bros Ultimate", "switch", ["eden", "x.nsp"])
    monkeypatch.setattr(games, "index", lambda **_: [fake])
    assert parse("play smash").tool == "launch_game"
    assert parse("launch smash").args == {"game": "Super Smash Bros Ultimate"}
    assert parse("play megalovania").tool == "play_song"


# ── music helpers ────────────────────────────────────────────────────────
def test_music_helpers():
    assert music.video_id("https://www.youtube.com/watch?v=abc123XYZ_-&list=RDabc") == "abc123XYZ_-"
    assert music.video_id("https://youtube.com/") is None
    assert music.mix_url("abc123") == "https://www.youtube.com/watch?v=abc123&list=RDabc123"
    assert music.fmt_time(65) == "1:05" and music.fmt_time(3725) == "1:02:05"


def test_queue_with_nothing_playing_says_play_it_now():
    class S:
        browser = None
        extras: dict = {}

    m = music.music_for(S())
    pos, st = asyncio.run(m.add(music.QueuedSong("x", "https://www.youtube.com/watch?v=x", "x")))
    assert pos == 0 and st is None and m.queue == []


# ── NEXUS's browser profile ──────────────────────────────────────────────
def _xpi(gecko_id: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("manifest.json", json.dumps({"browser_specific_settings": {"gecko": {"id": gecko_id}}}))
    return buf.getvalue()


def test_profile_prefs_and_ublock_check(tmp_path, monkeypatch):
    js = zen.profile_user_js()
    assert 'user_pref("extensions.autoDisableScopes", 0);' in js and 'user_pref("media.autoplay.default", 0);' in js
    assert zen._valid_ublock(_xpi(zen.UBLOCK_ID))
    assert not zen._valid_ublock(_xpi("evil@example.com")) and not zen._valid_ublock(b"not a zip")

    fetched = []

    async def fake_fetch(dest):
        fetched.append(dest)
        return True

    monkeypatch.setattr(zen, "fetch_ublock", fake_fetch)
    asyncio.run(zen.prepare_profile(tmp_path, adblock=True))
    assert (tmp_path / "user.js").read_text() == js
    assert fetched == [tmp_path / "extensions" / f"{zen.UBLOCK_ID}.xpi"]
    fetched.clear()
    asyncio.run(zen.prepare_profile(tmp_path, adblock=False))
    assert fetched == []


# ── phone ────────────────────────────────────────────────────────────────
def test_no_phone_is_not_mistaken_for_a_device(monkeypatch):
    from nexus.tools import devices

    async def fake_run(argv, timeout=15):
        return True, "0 devices found"

    async def no_sleep(_):
        return None

    monkeypatch.setattr(devices, "_run", fake_run)
    monkeypatch.setattr(devices.asyncio, "sleep", no_sleep)
    dev, why = asyncio.run(devices._phone_id())
    assert dev is None and "KDE Connect" in why


# ── the model is offered the new tools for the right requests ───────────
@pytest.mark.parametrize("text,tool", [
    ("launch minecraft", "launch_game"), ("what games do i have", "list_games"), ("ring my phone", "phone"),
    ("is my phone charging", "phone_status"), ("did my mum text me", "phone_messages"), ("what's playing", "now_playing"),
    ("queue bad apple", "queue_song"), ("skip this one", "music"), ("is my laptop overheating", "laptop_health"),
    ("turn on do not disturb", "do_not_disturb"),
])
def test_selector_offers_new_tools(text, tool):
    from nexus.core.tool_selector import ToolSelector
    from nexus.tools.builtin import build_registry
    from tests.helpers import make_services

    s = make_services()

    class B:
        connected = False

        def installed(self):
            return True

    s.browser = B()
    reg = build_registry([])
    tools = reg.available(s, set())
    have = {t.name for t in tools}
    # the phone tools need KDE Connect to be "available"; the selection is what's tested here
    tools += [t for t in reg.all() if t.name in ("phone", "phone_status", "phone_messages") and t.name not in have]
    names = [t.name for t in ToolSelector().select(text, tools)]
    assert tool in names


def test_launch_game_tool(monkeypatch):
    from nexus.tools.base import ToolContext
    from nexus.tools.games import LaunchGame
    from tests.helpers import make_services

    pool = [games.Game("Super Smash Bros Ultimate", "switch", ["eden", "x.nsp"]), games.Game("Minecraft", "minecraft", ["prismlauncher"])]
    launched = []
    monkeypatch.setattr(games, "index", lambda **_: pool)
    monkeypatch.setattr(games, "launch", lambda g: launched.append(g.name) or 1)
    ctx = ToolContext(services=make_services())
    ok = asyncio.run(LaunchGame().run(LaunchGame.Args(game="smash"), ctx))
    assert ok.ok and launched == ["Super Smash Bros Ultimate"] and "Eden" in ok.summary
    miss = asyncio.run(LaunchGame().run(LaunchGame.Args(game="halo infinite"), ctx))
    assert not miss.ok and launched == ["Super Smash Bros Ultimate"]
