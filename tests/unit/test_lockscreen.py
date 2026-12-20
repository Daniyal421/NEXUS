"""Lock screen: noticing it, when you really left, and the line under the clock."""
import asyncio
import os
import time
from types import SimpleNamespace

from nexus.companion import lockscreen as L


def test_finds_a_running_locker_by_name(tmp_path):
    me = tmp_path / "123"
    me.mkdir()
    (me / "comm").write_text("bash\n")
    assert not L.locker_running(tmp_path)
    (me / "comm").write_text("hyprlock\n")
    assert L.locker_running(tmp_path)


def test_idle_lock_counts_the_minutes_before_it(monkeypatch, tmp_path):
    async def no_extras(s):
        return ["21°C clear"]
    monkeypatch.setattr(L, "_extras", no_extras)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    now = time.time()
    activity = SimpleNamespace(idle=True, idle_since=now - 120, app="zen", title="NEXUS-KDE — Zen Browser",
                               _seg_start=now - 120 - 180 - 25 * 60)
    s = SimpleNamespace(desktop=None)
    away = asyncio.run(L.Away.begin(s, activity))
    assert abs(away.since - (now - 300)) < 2           # idle reported after 3 min, 2 min ago
    assert away.doing.startswith("zen") and "(25 min)" in away.doing

    listener = SimpleNamespace(since=lambda seconds: ["a", "b"])
    asyncio.run(away.write_line(s, listener))
    line = (tmp_path / "nexus" / "lockinfo").read_text()
    assert line.startswith("Away 5 min") and "2 notifications" in line and "21°C clear" in line
    assert oct(os.stat(tmp_path / "nexus" / "lockinfo").st_mode & 0o777) == "0o600"
    L.clear_line()
    assert not (tmp_path / "nexus" / "lockinfo").exists()


def test_duration_words():
    assert [L.duration(x) for x in (30, 600, 3900)] == ["less than a minute", "10 min", "1 h 5 min"]
