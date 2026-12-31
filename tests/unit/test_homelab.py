"""The homelab skill: status/urls/logs read freely, restart/update always ask, names resolve."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from nexus.core.fast_intents import parse
from nexus.security.policy import RiskLevel
from nexus.tools import homelab_tools as H

ROWS = [
    {"Service": "homepage", "State": "running", "Health": ""},
    {"Service": "pihole", "State": "running", "Health": "healthy"},
    {"Service": "jellyfin", "State": "exited", "Health": ""},
    {"Service": "immich-server", "State": "running", "Health": "unhealthy"},
]


@pytest.fixture
def lab(tmp_path, monkeypatch):
    (tmp_path / "compose.yaml").write_text("services: {}\n")
    (tmp_path / ".profiles").write_text("media photos\n")
    calls = []

    async def fake_run(argv, **kw):
        calls.append(argv)
        if "ps" in argv:
            return SimpleNamespace(ok=True, stdout="\n".join(json.dumps(r) for r in ROWS), stderr="")
        if "logs" in argv:
            return SimpleNamespace(ok=True, stdout="jellyfin-1  | started\njellyfin-1  | ready", stderr="")
        return SimpleNamespace(ok=True, stdout="", stderr="")

    monkeypatch.setattr(H.process, "run", fake_run)
    s = SimpleNamespace(config=SimpleNamespace(homelab=SimpleNamespace(dir=str(tmp_path))))
    return SimpleNamespace(s=s, calls=calls, ctx=SimpleNamespace(services=s), dir=tmp_path)


def _run(tool, ctx, **kw):
    return asyncio.run(tool.run(tool.Args(**kw), ctx))


def test_status_names_the_problems(lab):
    r = _run(H.Homelab(), lab.ctx, action="status")
    assert r.ok and (r.summary or r.error or "").startswith("2 of 4 homelab apps running")
    assert "jellyfin is exited" in (r.summary or r.error or "") and "immich-server is unhealthy" in (r.summary or r.error or "")
    # profiles from ./homelab up are passed to compose
    assert lab.calls[0][:6] == ["docker", "compose", "--project-directory", str(lab.dir), "--profile", "media"]


def test_logs_and_restart_resolve_spoken_names(lab):
    r = _run(H.Homelab(), lab.ctx, action="logs", app="Jellyfin")
    assert r.ok and "ready" in (r.summary or r.error or "")
    r = _run(H.Homelab(), lab.ctx, action="restart", app="immich")
    assert r.ok and lab.calls[-1][-2:] == ["restart", "immich-server"]
    r = _run(H.Homelab(), lab.ctx, action="restart", app="plex; rm -rf /")
    assert not r.ok and "no 'plex; rm -rf /'" in (r.summary or r.error or "")
    r = _run(H.Homelab(), lab.ctx, action="restart")
    assert not r.ok and (r.summary or r.error or "").startswith("Which app?")


def test_update_pulls_then_recreates(lab):
    r = _run(H.Homelab(), lab.ctx, action="update", app="pi-hole")
    assert r.ok
    assert lab.calls[-2][-3:] == ["pull", "--quiet", "pihole"] and lab.calls[-1][-3:] == ["up", "-d", "pihole"]


def test_restart_and_update_always_ask(lab):
    tool = H.Homelab()
    for action in ("restart", "update"):
        assert tool.assess(tool.Args(action=action, app="jellyfin"), lab.s).level == RiskLevel.DESTRUCTIVE
    for action in ("status", "urls", "logs"):
        assert tool.assess(tool.Args(action=action, app="jellyfin"), lab.s).level == RiskLevel.READ_ONLY


@pytest.mark.parametrize("q,args", [
    ("how's the homelab doing?", {"action": "status"}),
    ("restart pihole", {"action": "restart", "app": "pihole"}),
    ("update jellyfin", {"action": "update", "app": "jellyfin"}),
    ("show me the immich logs", {"action": "logs", "app": "immich"}),
    ("what are the homelab addresses", {"action": "urls"}),
])
def test_phrases(q, args):
    i = parse(q)
    assert i is not None and i.tool == "homelab" and i.args == args, (q, i)


def test_unrelated_phrases_are_left_alone():
    assert parse("restart my laptop") is None or parse("restart my laptop").tool != "homelab"
    assert parse("restart the homelab") is None   # which app? the model asks
