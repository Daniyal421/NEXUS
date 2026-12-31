"""JARVIS features: notification listener, activity, proactive speech, companion and device tools, Kokoro."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime
from pathlib import Path

import pytest

from nexus.companion.activity import ActivityTracker, clean_title
from nexus.companion.listener import NotificationListener, Seen, parse, redact
from nexus.companion.proactive import Proactive, is_late
from nexus.core.events import Event
from nexus.core.orchestrator import Orchestrator
from nexus.security.policy import RiskLevel
from nexus.tools.base import ToolContext
from nexus.tools.builtin import build_registry
from tests.helpers import FakeProvider, make_services


def _ctx(s):
    return ToolContext(services=s, cancel=asyncio.Event(), trace_id="t")


# ── listener ─────────────────────────────────────────────────────────────
def _busctl(app, title, body, urgency=1):
    return json.dumps({"type": "method_call", "member": "Notify", "payload": {"type": "susssasa{sv}i", "data": [
        app, 0, "", title, body, [], {"urgency": {"type": "y", "data": urgency}}, -1]}})


def test_listener_parses_busctl_json_and_hides_codes_and_secrets():
    n = parse(_busctl("Discord", "Sam", "you coming <b>tonight</b>?"))
    assert (n.app, n.title, n.body) == ("Discord", "Sam", "you coming tonight?")
    assert "482913" not in parse(_busctl("Messages", "Bank", "Your verification code is 482913")).body
    assert "sk-ant" not in redact("key sk-ant-api03-" + "a" * 40)
    assert parse("not json") is None


# ── activity ─────────────────────────────────────────────────────────────
def test_activity_records_focus_segments_and_recaps_without_private_titles():
    async def go():
        s = make_services()
        a = ActivityTracker(s)
        await a.start()
        # anchor inside today so the "today" recap holds whatever time the tests run
        t = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp() + 5000
        rows = [(t - 4000, t - 2200, "code", "main.py - NEXUS"), (t - 2200, t - 1000, "zen", clean_title("zen", "YouTube — Zen Browser")),
                (t - 1000, t - 400, "zen", clean_title("zen", "Private Browsing — Zen Browser"))]
        for r in rows:
            await s.store.call(s.store.execute, "INSERT INTO activity(started_at, ended_at, app, title) VALUES (?,?,?,?)", r)
        return await a.recap("today")

    recap = asyncio.run(go())
    apps = {x["app"]: x for x in recap["apps"]}
    assert apps["code"]["minutes"] == 30 and apps["zen"]["minutes"] == 30
    assert apps["zen"]["mostly"] == ["YouTube"], "browser suffix stripped, private window not recorded"
    assert clean_title("keepassxc", "Passwords.kdbx") == ""


def test_coming_back_after_a_long_break_resets_the_stretch():
    async def go():
        s = make_services()
        a = ActivityTracker(s)
        events = []
        s.bus.subscribe("user.*", lambda e: events.append((e.type, e.payload)))
        a.active_since = time.time() - 3 * 3600
        await a.set_idle(True)
        a.idle_since = time.time() - 900  # away 15 min
        away = await a.set_idle(False)
        await asyncio.sleep(0.05)
        return a, away, events

    a, away, events = asyncio.run(go())
    assert 890 < away < 910 and a.stretch_minutes() < 1
    assert events[-1][0] == "user.active" and events[-1][1]["away_seconds"] > 800


# ── proactive gate ───────────────────────────────────────────────────────
def _proactive(provider=None, **cfg):
    s = make_services(provider or FakeProvider(["Battery's low, plug in."]), **cfg)
    o = Orchestrator(s, build_registry([]))
    p = Proactive(s, o)
    said = []
    s.bus.subscribe("assistant.proactive", lambda e: said.append(e.payload))
    return s, p, said


def test_proactive_speaks_in_its_own_words_and_records_it_in_the_conversation():
    async def go():
        s, p, said = _proactive()
        text = await p.say("battery", {"percent": 18})
        await asyncio.sleep(0.05)
        history = p.orch.conversation.history()
        return text, said, history

    text, said, history = asyncio.run(go())
    assert text == "Battery's low, plug in." and said[0]["kind"] == "battery"
    assert history[-1].role == "assistant" and history[-1].content == text, "a reply to it has context"


def test_reminders_and_messages_are_said_verbatim_without_the_model():
    async def go():
        s, p, said = _proactive()
        r = await p.say("reminder", {"text": "call the dentist"})
        return r, s.provider.calls

    text, calls = asyncio.run(go())
    assert text == "Reminder: call the dentist" and calls == []


@pytest.mark.parametrize("setup, kind, expect", [
    (lambda s, p: setattr(s.config.notifications, "muted", True), "reminder", None),
    (lambda s, p: setattr(p, "quiet_until", time.time() + 600), "battery", None),
    (lambda s, p: setattr(p, "quiet_until", time.time() + 600), "reminder", "Reminder: x"),
    (lambda s, p: p._spoken.extend([time.time()] * 6), "battery", None),
    (lambda s, p: p._spoken.extend([time.time()] * 6), "reminder", "Reminder: x"),
    (lambda s, p: setattr(s.config.proactive, "enabled", False), "reminder", None),
])
def test_the_gate(setup, kind, expect):
    async def go():
        s, p, said = _proactive(FakeProvider(["Battery's low."]))
        s.config.proactive.skip_when_fullscreen = False
        setup(s, p)
        return await p.say(kind, {"text": "x", "percent": 15})

    result = asyncio.run(go())
    assert (result is None) if expect is None else (result is not None and result.startswith(expect.split(":")[0]))


def test_quiet_hours_hold_back_social_lines_but_not_urgent_ones():
    async def go():
        s, p, _ = _proactive(FakeProvider(["Stretch?"]))
        s.config.notifications.quiet_hours_start = "00:00"
        s.config.notifications.quiet_hours_end = "23:59"
        return await p.say("break", {"hours": "3 hours"}), await p.say("reminder", {"text": "pills"})

    social, urgent = asyncio.run(go())
    assert social is None and urgent == "Reminder: pills"


def test_battery_warns_once_per_threshold_while_discharging(monkeypatch):
    levels = iter([(25, "Discharging"), (19, "Discharging"), (18, "Discharging"), (9, "Discharging"), (60, "Charging"), (19, "Discharging")])
    monkeypatch.setattr("nexus.companion.proactive.battery", lambda: next(levels))

    async def go():
        s, p, said = _proactive(FakeProvider(["low"] * 6))
        s.config.proactive.skip_when_fullscreen = False
        for _ in range(6):
            await p._check_battery()
        await asyncio.sleep(0.05)
        return said

    said = asyncio.run(go())
    assert len(said) == 3, [x["kind"] for x in said]  # 19 (≤20), 9 (≤10), and 19 again after charging


def test_reminder_notifications_become_spoken_reminders():
    async def go():
        s, p, said = _proactive()
        await p._on_notification_shown(Event("notification.shown", {"source": "automation", "title": "Reminder 12-18 09:00 dentist", "body": "call the dentist"}))
        return said

    assert asyncio.run(go())[0]["text"] == "Reminder: call the dentist"


def test_message_bursts_become_one_line_and_skip_the_app_you_are_in(monkeypatch):
    async def go():
        s, p, said = _proactive()

        async def fast(_):
            return None
        monkeypatch.setattr(asyncio, "sleep", fast)
        p.activity = type("A", (), {"app": "vesktop"})()
        await p._on_desktop_notification(Event("desktop.notification", {"app": "Discord", "title": "Sam", "body": "hi"}))
        await p._on_desktop_notification(Event("desktop.notification", {"app": "Discord", "title": "Aisha", "body": "yo"}))
        await p._on_desktop_notification(Event("desktop.notification", {"app": "vesktop", "title": "Raj", "body": "?"}))
        await p._msg_flush
        return said

    said = asyncio.run(go())
    assert len(said) == 1 and "2 on Discord from Aisha, Sam" in said[0]["text"] and "Raj" not in said[0]["text"]


def test_late_night_window():
    at = lambda t: datetime.fromisoformat(f"2026-12-18T{t}")
    assert is_late(at("01:31"), "01:30") and not is_late(at("00:30"), "01:30") and not is_late(at("05:00"), "01:30")
    assert is_late(at("23:50"), "23:45") and is_late(at("02:00"), "23:45") and not is_late(at("22:00"), "23:45")


def test_once_per_day_survives_a_restart():
    s, p, _ = _proactive()
    assert p._once_per_day("briefed") and not p._once_per_day("briefed")
    p2 = Proactive(s, p.orch)
    assert not p2._once_per_day("briefed")


# ── tools ────────────────────────────────────────────────────────────────
def test_weather_asks_only_for_places_other_than_home():
    reg = build_registry([])
    t = reg.get("get_weather")
    s = make_services(companion__location="Pune")
    assert t.assess(t.Args(), s).level == RiskLevel.READ_ONLY
    assert t.assess(t.Args(place="pune"), s).level == RiskLevel.READ_ONLY
    assert t.assess(t.Args(place="Tokyo"), s).level == RiskLevel.SENSITIVE
    s2 = make_services()
    r = asyncio.run(t.run(t.Args(), _ctx(s2)))
    assert not r.ok and "set_location" in r.summary


def test_set_location_saves_to_the_config_file(tmp_path):
    import dataclasses

    s = make_services()
    s.config.paths = dataclasses.replace(s.config.paths, config_dir=tmp_path)
    t = build_registry([]).get("set_location")
    r = asyncio.run(t.run(t.Args(place="Pune, India"), _ctx(s)))
    assert r.ok and s.config.companion.location == "Pune, India"
    assert 'location = "Pune, India"' in (tmp_path / "config.toml").read_text()


def test_watch_job_reports_when_a_download_finishes(tmp_path, monkeypatch):
    from nexus.tools import companion_tools as ct

    target = tmp_path / "big.iso"
    part = tmp_path / "big.iso.part"
    part.write_text("x")
    real_sleep = asyncio.sleep

    async def fast(_):
        await real_sleep(0)
    monkeypatch.setattr(ct.asyncio, "sleep", fast)

    async def go():
        s, p, said = _proactive(security__allowed_roots=[str(tmp_path)])
        s.extras["proactive"] = p
        t = ct.WatchJob()
        r = await t.run(t.Args(kind="file", target=str(target), message="Your ISO is downloaded."), _ctx(s))
        for _ in range(20):
            await real_sleep(0)
        part.rename(target)
        for _ in range(400):  # real time, not loop ticks: the file check runs in a thread
            await real_sleep(0.005)
            if said:
                break
        return r, said

    r, said = asyncio.run(go())
    assert r.ok and said and said[0]["text"] == "Your ISO is downloaded."


def test_watch_job_rejects_unknown_processes():
    from nexus.tools.companion_tools import WatchJob

    r = asyncio.run(WatchJob().run(WatchJob.Args(target="definitely-not-running-xyz"), _ctx(make_services())))
    assert not r.ok


def test_clipboard_refuses_secrets(monkeypatch):
    from nexus.core import process
    from nexus.tools.companion_tools import GetClipboard

    async def fake_run(argv, **kw):
        return process.ProcessResult(argv, 0, "hunter2 sk-ant-api03-" + "b" * 40, "")
    monkeypatch.setattr(process, "run", fake_run)
    r = asyncio.run(GetClipboard().run(GetClipboard.Args(), _ctx(make_services())))
    assert not r.ok and "password" in r.summary


def test_brightness_builds_the_right_command(monkeypatch):
    from nexus.core import process
    from nexus.tools.devices import SetBrightness

    seen = []

    async def fake_run(argv, **kw):
        seen.append(argv)
        return process.ProcessResult(argv, 0, "amdgpu_bl1,backlight,120,40%,300", "")
    monkeypatch.setattr(process, "run", fake_run)
    r = asyncio.run(SetBrightness().run(SetBrightness.Args(percent=40), _ctx(make_services())))
    assert r.ok and seen[-1] == ["brightnessctl", "--class=backlight", "-m", "set", "40%"] and "40%" in r.summary


def test_power_and_sms_always_ask():
    reg = build_registry([])
    s = make_services()
    power = reg.get("power_action")
    assert power.assess(power.Args(action="poweroff"), s).level == RiskLevel.DESTRUCTIVE
    assert power.assess(power.Args(action="suspend"), s).level == RiskLevel.SENSITIVE
    phone = reg.get("phone")
    assert phone.assess(phone.Args(action="sms", to="+1", text="hi"), s).level == RiskLevel.DESTRUCTIVE
    assert reg.get("wifi_connect").risk == RiskLevel.SENSITIVE


def test_proactive_control_quiet_and_off(tmp_path):
    from nexus.tools.companion_tools import ProactiveControl

    async def go():
        import dataclasses

        s, p, _ = _proactive()
        s.config.paths = dataclasses.replace(s.config.paths, config_dir=tmp_path)
        s.extras["proactive"] = p
        t = ProactiveControl()
        await t.run(t.Args(action="quiet", minutes=30), _ctx(s))
        quiet = p.quiet_until - time.time()
        await t.run(t.Args(action="off"), _ctx(s))
        return quiet, s.config.proactive.enabled, (tmp_path / "config.toml").read_text()

    quiet, enabled, saved = asyncio.run(go())
    assert 1700 < quiet <= 1800 and not enabled and "enabled = false" in saved


def test_requests_starting_with_stop_words_are_not_swallowed():
    from nexus.voice.engine import STOP_WORDS

    assert STOP_WORDS.match("stop") and STOP_WORDS.match("Okay, shut up please.")
    for request in ("be quiet for an hour", "stop talking on your own", "cancel my 3pm reminder"):
        assert not STOP_WORDS.match(request)


# ── Kokoro ───────────────────────────────────────────────────────────────
def test_kokoro_falls_back_to_piper_when_its_files_are_missing(tmp_path):
    from nexus.core.config import load_config
    from nexus.voice.tts import KokoroTTS, PiperTTS, make_tts

    cfg = load_config().voice.tts
    cfg.kokoro_model = str(tmp_path / "missing.onnx")
    assert isinstance(make_tts(cfg), PiperTTS)
    cfg.engine = "kokoro"
    cfg.kokoro_model = load_config().voice.tts.kokoro_model
    if Path(cfg.kokoro_model).expanduser().is_file():
        assert isinstance(make_tts(cfg), KokoroTTS)


def test_calendar_reads_local_ics_with_recurring_events(tmp_path):
    from datetime import timedelta

    from nexus.companion import calendar as cal

    today = datetime.now().astimezone()
    start = (today - timedelta(days=7)).replace(hour=10, minute=0, second=0, microsecond=0)
    ics = tmp_path / "me.ics"
    ics.write_text(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:test\r\nBEGIN:VEVENT\r\nUID:1\r\n"
        f"DTSTART:{start.astimezone(__import__('datetime').timezone.utc):%Y%m%dT%H%M%SZ}\r\n"
        f"DTEND:{(start + timedelta(minutes=30)).astimezone(__import__('datetime').timezone.utc):%Y%m%dT%H%M%SZ}\r\n"
        "RRULE:FREQ=DAILY\r\nSUMMARY:Standup\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
    cfg = make_services(companion__calendar_files=[str(ics)], companion__calendar_url_file=str(tmp_path / "none")).config.companion
    assert cal.configured(cfg)
    events = asyncio.run(cal.day_agenda(cfg, "tomorrow"))
    assert [e["title"] for e in events] == ["Standup"]
    assert cal.describe(events[0]).endswith("Standup") and ":" in cal.describe(events[0])


def test_a_long_stretch_in_one_window_is_saved_periodically():
    async def go():
        s = make_services()
        a = ActivityTracker(s)
        await a.start()
        a.app, a.title = "code", "main.py"
        a._seg_start = time.time() - 400
        await a.tick()
        return await s.store.call(s.store.query, "SELECT app, ended_at - started_at AS d FROM activity")

    rows = asyncio.run(go())
    assert len(rows) == 1 and rows[0]["app"] == "code" and rows[0]["d"] >= 399


def test_stop_listening_phrases_close_the_mic_but_media_requests_do_not():
    from nexus.voice.engine import MUTE_WORDS, STOP_WORDS
    for said in ["stop listening", "Nexus, stop listening.", "stop listening to me please", "mute yourself",
                 "turn off the mic", "turn off your microphone for now"]:
        assert MUTE_WORDS.match(said), said
        assert not STOP_WORDS.match(said), said
    # "mute" alone means the sound; "go to sleep" could mean suspend the PC
    for said in ["mute", "mute the volume", "stop listening to music", "go to sleep", "turn off the lights"]:
        assert not MUTE_WORDS.match(said), said


def test_small_talk_hours_window_wraps_midnight():
    from datetime import datetime

    from nexus.companion.proactive import in_hours

    at = lambda hm: datetime.strptime(f"2026-12-18 {hm}", "%Y-%m-%d %H:%M")  # noqa: E731
    assert in_hours(at("12:00"), "10:00-23:00") and not in_hours(at("23:30"), "10:00-23:00")
    assert in_hours(at("01:00"), "09:00-02:00") and in_hours(at("22:00"), "09:00-02:00")
    assert not in_hours(at("03:00"), "09:00-02:00")
    assert in_hours(at("03:00"), "nonsense")


def test_small_talk_repeats_are_detected():
    from nexus.companion.proactive import too_similar

    said = ["Still up, huh? Kitty's got your terminal open, probably finishing that chat."]
    assert too_similar("Still up, huh? Kitty’s got your terminal open — probably finishing that chat!", said)
    assert not too_similar("Overcast tomorrow, 17 to 26 degrees, so no rain to worry about.", said)


def test_talking_over_nexus_needs_a_real_sentence():
    from nexus.voice.engine import is_barge_in

    for said in ["wait, what about tomorrow?", "no I meant the other one", "can you open firefox"]:
        assert is_barge_in(said), said
    for said in ["mm", "okay", "yeah thanks", "[music]", "(laughs)", "huh", "oh nice", "what?"]:
        assert not is_barge_in(said), said


def test_corrections_are_recognised():
    from nexus.memory.manager import is_correction

    for said in ["No, I meant the other one", "nope, Zen not Firefox", "that's not what I asked", "I said London",
                 "you misunderstood me", "Nexus, no, the blue one", "wrong song"]:
        assert is_correction(said), said
    for said in ["notify me at 5", "nothing much", "now play music", "knowing you, it's fine", "what did I say yesterday?"]:
        assert not is_correction(said), said


def test_a_correction_saves_one_lesson():
    s = make_services(FakeProvider(['{"lesson": "When the user says browser they mean Zen, not Firefox."}']))

    async def go():
        m = await s.memory.learn_from_correction("open my browser", "Opened Firefox.", "no, I meant Zen")
        none = await s.memory.learn_from_correction("open my browser", "Opened Zen.", "thanks")  # not a correction
        lines = await s.memory.context_for("open the browser")
        return m, none, lines

    m, none, lines = asyncio.run(go())
    assert m and m.kind == "correction" and none is None
    assert any(line.startswith("[correction]") and "Zen" in line for line in lines)


def test_explain_selection_picks_the_right_request():
    from nexus.ui.selection import build_request, kind_of

    assert kind_of('Traceback (most recent call last):\n  File "x.py", line 3\nKeyError: \'a\'') == "error"
    assert kind_of("error[E0382]: borrow of moved value: `v`") == "error"
    assert kind_of("def f(x):\n    return x * 2\n\nprint(f(3))") == "code"
    assert kind_of("The quick brown fox jumps over the lazy dog. It was a sunny day.") == "text"
    req = build_request("x" * 7000)
    assert "cut off" in req and len(req) < 6300
    assert build_request("entropy").startswith("Explain or define")
    from nexus.ui.selection import is_selection_request
    assert is_selection_request(req) and not is_selection_request("explain how my disk is doing")


def test_routine_summaries_work_for_every_trigger_type():
    from nexus.automation.engine import Routine

    r = Routine.model_validate({"name": "gn", "trigger": {"type": "phrase", "phrase": "goodnight"},
                                "actions": [{"tool": "media_control", "arguments": {"action": "pause"}}, {"say": "Night."}]})
    assert r.summary() == "when you say 'goodnight' → media_control(action='pause'), say 'Night.'"
    t = Routine.model_validate({"name": "t", "trigger": {"type": "time", "at": "07:30"}, "actions": [{"notify": "hi"}]})
    assert t.summary().startswith("at 07:30 daily")


def test_when_i_say_requests_go_to_the_routine_planner():
    from nexus.core.orchestrator import _WANTS_VOICE_ROUTINE

    assert _WANTS_VOICE_ROUTINE.search("When I say goodnight, lock the screen")
    assert _WANTS_VOICE_ROUTINE.search("whenever I tell you work mode open kitty")
    assert not _WANTS_VOICE_ROUTINE.search("what did I say yesterday?")


def test_voice_routine_planner_resolves_each_step_then_asks_to_save(monkeypatch):
    import types

    from nexus.ai.provider import ToolCall
    from nexus.automation.engine import AutomationEngine, Routine
    from nexus.core.tool_selector import ToolSelector
    from nexus.tools.base import ToolResult

    provider = FakeProvider([[ToolCall("lock_screen", {})],
                             [ToolCall("media_control", {"action": "pause"})]])
    s = make_services(provider)
    reg = build_registry()
    s.desktop = types.SimpleNamespace(available=True, pointer_ready=lambda: (True, ""), input_ready=lambda: (True, ""), capture_ready=lambda: (True, ""))
    submitted = []

    class Exec:
        async def execute(self, call, ctx, **kw):
            submitted.append((call.name, Routine.model_validate(call.arguments)))
            return ToolResult.success("saved")

    eng = AutomationEngine(s)
    eng.orchestrator = types.SimpleNamespace(selector=ToolSelector(), registry=reg, executor=Exec())
    s.automation = eng
    tool = reg.get("create_voice_routine")
    res = asyncio.run(tool.run(tool.Args(phrase="Goodnight!", steps=["lock the screen", "pause the music"]), ToolContext(services=s)))
    assert res.ok and submitted[0][0] == "create_routine"
    r = submitted[0][1]
    assert r.trigger.phrase == "goodnight" and [a.tool for a in r.actions] == ["lock_screen", "media_control"]
    assert r.actions[1].arguments == {"action": "pause"}


def test_voice_blends_and_emoticons():
    from nexus.ai.prompts import PERSONALITIES
    from nexus.voice.tts import parse_voice, speakable

    assert parse_voice("af_heart*0.7+am_puck*0.3") == [("af_heart", 0.7), ("am_puck", 0.3)]
    assert parse_voice("bm_george") == [("bm_george", 1.0)]
    assert speakable("Yay, downloads is open :3 >w< ehe~") == "Yay, downloads is open"
    assert "A feel for the tone" in PERSONALITIES["femboy"]  # proactive phrasing splits on this


def test_pitch_shift_keeps_length_proportional():
    import numpy as np

    from nexus.voice.tts import shift_pitch

    sr = 24000
    tone = np.sin(2 * np.pi * 200 * np.arange(sr) / sr).astype(np.float32)
    up = shift_pitch(tone, 2 ** (2.5 / 12))
    assert abs(len(up) - sr / 2 ** (2.5 / 12)) < 2
    # the tone now sits ~2.5 semitones higher
    freq = np.argmax(np.abs(np.fft.rfft(up))) * sr / len(up)
    assert 220 < freq < 240


def test_mode_phrases():
    from nexus.companion.modes import parse

    for said, want in [("normal mode", "normal"), ("Nexus, switch back to normal mode please", "normal"),
                       ("be normal", "normal"), ("cute mode", "cute"), ("switch to cute mode", "cute"),
                       ("okay go back to femboy mode", "cute"), ("be cute again", "cute")]:
        assert parse(said) == want, said
    for said in ["is this normal?", "that's so cute", "what mode are you in", "make the screen normal brightness"]:
        assert parse(said) is None, said


def test_switching_mode_changes_personality_and_voice_together(tmp_path):
    from nexus.companion import modes

    s = make_services()  # conftest points the config file at a temp dir
    seen = []
    s.bus.subscribe("assistant.mode", lambda e: seen.append(e.payload["mode"]))

    async def go():
        await modes.switch(s, "normal")
        first = (s.config.general.personality, s.config.voice.tts.kitten_voice, s.config.voice.tts.pitch)
        await modes.switch(s, "toggle")
        return first

    first = asyncio.run(go())
    assert first == ("sophisticated", "danny", 0.0) and s.config.voice.tts.supertonic_voice == "F2"
    assert s.config.general.personality == "femboy" and s.config.voice.tts.pitch == 0.0
    assert s.config.voice.tts.engine == "kitten" and s.config.voice.tts.kitten_voice == "danny*0.5+serena*0.5"
    assert modes.current(s) == "cute" and seen == ["normal", "cute"]
    assert 'current = "cute"' in s.config.paths.config_file.read_text()


def test_cute_text_is_smoothed_for_speech_only():
    from nexus.voice.tts import speakable

    assert speakable("Eh? S-stop, I'm just doing my job…") == "Eh? stop, I'm just doing my job…"
    assert speakable("Hehe, okay! Your downloads folder is open.") == "okay! Your downloads folder is open."
    assert speakable("Yayyy!! I knew you would~ What was it?") == "Yay!! I knew you would. What was it?"
    assert speakable("Hmph, rude. Let me try another way.") == "rude. Let me try another way."
    assert speakable("Turn on the e-mail client, buy a T-shirt") == "Turn on the e-mail client, buy a T-shirt"
    assert speakable("Aww. Eek, so many errors.") == "Aww. Eek, so many errors."


def test_supertonic_gets_real_laughs_and_sighs():
    from nexus.voice.tts import speakable

    assert speakable("Hehe, okay! It's open.", tags=True) == "<laugh> okay! It's open."
    assert speakable("*sigh* fine, retrying.", tags=True) == "<sigh> fine, retrying."
    assert speakable("Hehe hehe, done", tags=True) == "<laugh> done"
    assert speakable("*sigh* fine, retrying.") == "fine, retrying."  # Kokoro can't, so it's dropped
    assert speakable("Eh? S-stop", tags=True) == "Eh? stop"


def test_make_tts_falls_back_from_supertonic(monkeypatch):
    import builtins

    from nexus.core.config import TTSConfig
    from nexus.voice import tts as T

    real_import = builtins.__import__

    def no_supertonic(name, *a, **k):
        if name == "supertonic":
            raise ImportError("not installed")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", no_supertonic)
    engine = T.make_tts(TTSConfig(engine="supertonic"))
    assert not isinstance(engine, T.SupertonicTTS)


def test_slow_welcome_back_is_not_cut_off_by_the_event_bus():
    """The bus cancels handlers after 10 s; a briefing can take longer, so it must run on its own."""
    from nexus.companion import briefing

    async def go():
        s, p, said = _proactive(proactive__morning_briefing=False, proactive__welcome_back_minutes=1)
        s.bus._handler_timeout = 0.1
        spoken = []

        async def slow_gather(*a, **k):
            await asyncio.sleep(0.4)  # longer than the bus allows
            return {}

        async def fake_say(kind, facts, **k):
            spoken.append(kind)
            return "hi"

        from nexus.companion import lockscreen
        orig, orig_locked = briefing.gather, lockscreen.locker_running
        briefing.gather = slow_gather
        lockscreen.locker_running = lambda: False  # independent of this machine's lock screen
        p.say = fake_say
        try:
            await p._on_user_active(Event("user.active", {"away_seconds": 600}))
            for _ in range(50):  # up to 5 s: CI machines can be slow
                if spoken:
                    break
                await asyncio.sleep(0.1)
        finally:
            briefing.gather, lockscreen.locker_running = orig, orig_locked
        return spoken

    assert asyncio.run(go()) == ["welcome"]


def test_kitten_phonemes_and_blends(tmp_path):
    """Kitten TTS: dictionary words, espeak for unknown ones, punctuation kept, voice blends."""
    import json

    import numpy as np
    import pytest

    pytest.importorskip("kokoro_onnx")
    from nexus.core.config import TTSConfig
    from nexus.voice.tts import KittenTTS

    (tmp_path / "g2p").mkdir()
    (tmp_path / "g2p/cmu_misaki_us.json").write_text(json.dumps({"okay": "ˌOkˈA", "open": "ˈOpən"}))
    k = KittenTTS(TTSConfig(engine="kitten", kitten_voice="danny*1+serena*3", kitten_dir=str(tmp_path)))
    k._dict = json.loads((tmp_path / "g2p/cmu_misaki_us.json").read_text())

    class Esp:
        def phonemize(self, word, lang):
            return f"<{word}>"

    k._espeak = Esp()
    assert k.phonemes("Okay! It's open.") == "ˌOkˈA! <It's> ˈOpən."
    k._packs = {"danny": np.ones((510, 256)), "serena": np.zeros((510, 256))}
    assert np.allclose(k._voice(), 0.25)


def test_cloud_text_turns_cute_bits_into_v3_tags():
    from nexus.voice.tts import cloud_speakable

    assert cloud_speakable("Eh? S-stop, I'm just doing my job… hehe~") == "Eh? S-stop, I'm just doing my job… [giggles]"
    assert cloud_speakable("Hmph, rude. *sigh* Fine.") == "[huffs] hmph, rude. [sighs] Fine."
    assert cloud_speakable("Hehe hehe okay") == "[giggles] okay"


def _eleven(monkeypatch, handler):
    import httpx
    import numpy as np

    from nexus.core.config import TTSConfig
    from nexus.voice import tts as T

    monkeypatch.setattr(T, "elevenlabs_key", lambda: "test-key")
    el = T.ElevenLabsTTS(TTSConfig(engine="elevenlabs", elevenlabs_voice_id="v123"))
    spoken_locally = []

    class Local:
        sample_rate = 24000

        async def load(self):
            pass

        async def synthesize(self, text):
            spoken_locally.append(text)
            return np.ones(10, np.int16)

    el.local = Local()
    el._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    el._key = "test-key"
    return el, spoken_locally


def test_elevenlabs_sends_tags_and_falls_back_locally(monkeypatch):
    import httpx
    import numpy as np

    sent = []

    def ok(request):
        if request.method == "GET":
            return httpx.Response(401)
        sent.append((request.url.path, request.headers["xi-api-key"], json.loads(request.content)))
        return httpx.Response(200, content=np.arange(4, dtype="<i2").tobytes())

    el, local = _eleven(monkeypatch, ok)
    audio = asyncio.run(el.synthesize("Hehe, okay!"))
    assert list(audio) == [0, 1, 2, 3] and not local
    assert sent[0][0] == "/v1/text-to-speech/v123" and sent[0][1] == "test-key"
    assert sent[0][2] == {"text": "[giggles] okay!", "model_id": "eleven_v3"}

    # a secret never leaves the machine
    asyncio.run(el.synthesize("your token is ghp_abcdefghijklmnopqrstuvwxyz0123456789"))
    assert len(sent) == 1 and len(local) == 1

    # out of credits → local voice, and the cloud is left alone for a while
    el2, local2 = _eleven(monkeypatch, lambda r: httpx.Response(401 if r.method == "GET" else 402, text="quota exceeded"))
    asyncio.run(el2.synthesize("One."))
    asyncio.run(el2.synthesize("Two."))
    assert local2 == ["One.", "Two."] and el2._paused_until > 0



def test_cute_sounds_reach_elevenlabs_but_not_the_local_voice():
    from nexus.voice.tts import cloud_speakable, speakable

    line = "Mhm, connected and happy, nya~ *blushes* Ehehe."
    assert cloud_speakable(line) == "Mhm, connected and happy, nya [flustered] [giggles]"
    assert "nya" not in speakable(line) and "Ehehe" not in speakable(line)


def test_personalities_exist():
    from nexus.ai.prompts import PERSONALITIES

    assert "nya" in PERSONALITIES["femboy"] and "Linux veteran" in PERSONALITIES["guy"]


def test_switching_mode_starts_a_fresh_conversation():
    from nexus.app.runtime import NexusRuntime
    from nexus.core.events import Event

    calls = []
    rt = object.__new__(NexusRuntime)

    class Orch:
        def new_conversation(self):
            calls.append("new")

    rt.orchestrator, rt.voice = Orch(), None
    rt._on_mode_changed(Event("assistant.mode", {"mode": "normal", "engine_changed": False}))
    assert calls == ["new"]


def test_nya_is_not_said_twice_in_a_row():
    from nexus.ai.provider import ChatMessage
    from nexus.core.orchestrator import _habit_note

    said = [ChatMessage("user", "hi"), ChatMessage("assistant", "Mhm, connected, nya.")]
    plain = [ChatMessage("user", "hi"), ChatMessage("assistant", "O-oh, hi!")]
    assert "nya" in _habit_note("femboy", said)
    assert _habit_note("femboy", plain) == "" and _habit_note("guy", said) == ""


@pytest.mark.parametrize("raw,clean", [
    ("Alright, pookie bear. I’ll just go quiet.", "Alright. I’ll just go quiet."),
    ("Hey pookie bear! What's up?", "Hey! What's up?"),
    ("Sure thing, babe.", "Sure thing."),
    ("Yep, connected, nya~ Hehe.", "Yep, connected."),
    ("*blushes* S-stop, it's done.", "Stop, it's done."),
    ("Done~ Anything else?", "Done. Anything else?"),
    ("Anytime, man. Got your back.", "Anytime, man. Got your back."),
    ("I love Linux, and I love Hyprland.", "I love Linux, and I love Hyprland."),
    ("Your photos are in ~/Pictures.", "Your photos are in ~/Pictures."),
    ("Use **bold** and a*b*c, buy a T-shirt.", "Use **bold** and a*b*c, buy a T-shirt."),
])
def test_normal_mode_never_says_pet_names_or_cute_tics(raw, clean):
    from nexus.core.orchestrator import scrub_cute

    assert scrub_cute(raw, start=True) == clean


def test_scrub_applies_to_streamed_replies_outside_cute_mode():
    from nexus.core.events import EventType

    async def go(personality):
        s = make_services(FakeProvider(["Alright, pookie bear. I’ll just go quiet~ Hehe."]), general__personality=personality)
        from nexus.core.orchestrator import Orchestrator

        from nexus.tools.builtin import build_registry

        o = Orchestrator(s, build_registry())
        chunks = []
        s.bus.subscribe(EventType.RESPONSE_CHUNK, lambda e: chunks.append(e.payload.get("text", "")))
        from nexus.ai.provider import ChatMessage

        reply, _ = await o._generate("m", [ChatMessage("user", "shut up")], None)
        await asyncio.sleep(0.05)
        return reply, "".join(chunks)

    reply, shown = asyncio.run(go("guy"))
    assert "pookie" not in (reply + shown).lower() and "hehe" not in (reply + shown).lower()
    reply, _ = asyncio.run(go("femboy"))
    assert "pookie" in reply  # cute mode is left alone


def test_lively_mode_varies_how_it_reacts():
    import random
    from types import SimpleNamespace as M

    from nexus.ai.prompts import PERSONALITIES
    from nexus.companion.vibe import Vibe, moment

    assert "lively" in PERSONALITIES and "nya" in PERSONALITIES["lively"]  # (as a habit it must NOT have)
    assert moment("I finally fixed it!") == "win" and moment("im so tired today") == "down"
    assert moment("open steam") == "command" and moment("should I get a mac or a thinkpad") == "opinion"
    v = Vibe(random.Random(1))
    history = [M(role="user", content="hey"), M(role="assistant", content="Ooh, hey! What's up?"),
               M(role="user", content="not much"), M(role="assistant", content="Nice. Wanna do something fun?")]
    note = v.note("I finally got my rice working", history)
    assert '"Ooh"' in note and '"Nice"' in note and 'not "Nice Wanna' in note
    assert "question" in note  # ended the last two with a question
    spins = {v.note("I finally got my rice working", []) for _ in range(4)}
    assert len(spins) >= 3  # doesn't react the same way every time
    down = v.note("I'm exhausted", [])
    assert "no jokes" in down or "gentle" in down or "warm" in down


def test_sharing_news_never_forces_a_tool():
    from nexus.companion.vibe import moment

    # these mention desktop things but are news or feelings, not requests
    for said in ("I finally got my hyprlock looking good", "thanks for opening steam", "ugh my terminal broke and I'm so tired"):
        assert moment(said) in ("win", "down", "praise", "greeting"), said


def test_each_mode_can_have_its_own_elevenlabs_voice():
    from nexus.companion import modes
    from nexus.companion.vibe import butler_note
    from types import SimpleNamespace as M

    s = make_services()
    s.config.voice.tts.elevenlabs_voice_id = "shared"
    s.config.modes.normal.engine = s.config.modes.cute.engine = "elevenlabs"
    s.config.modes.normal.elevenlabs_voice_id = "butler-voice"
    s.config.modes.cute.elevenlabs_voice_id = "cute-voice"
    asyncio.run(modes.switch(s, "normal"))
    assert s.config.voice.tts.elevenlabs_voice_id == "butler-voice" and s.config.general.personality == "sophisticated"
    asyncio.run(modes.switch(s, "cute"))
    assert s.config.voice.tts.elevenlabs_voice_id == "cute-voice"
    s.config.modes.normal.elevenlabs_voice_id = ""  # not set: keeps whatever [voice.tts] has
    asyncio.run(modes.switch(s, "normal"))
    assert s.config.voice.tts.elevenlabs_voice_id == "cute-voice"

    note = butler_note("open steam", [M(role="assistant", content="Splendid, Sir. Steam is open.")])
    assert '"Splendid"' in note and 'not "Splendid Sir' in note


def test_cute_mode_can_be_switched_off():
    import pytest

    from nexus.companion import modes

    s = make_services()
    s.config.modes.cute_enabled = False
    s.config.modes.current = "cute"  # an old setting doesn't bring it back
    assert modes.current(s) == "normal"
    for name in ("cute", "toggle"):
        with pytest.raises(ValueError, match="turned off"):
            asyncio.run(modes.switch(s, name))
    assert asyncio.run(modes.switch(s, "normal")) == "normal"
