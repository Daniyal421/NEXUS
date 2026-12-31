"""Pointing: the right label is found, scaled to logical pixels, and the panel gets a 'point' message."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from nexus.tools.base import ToolContext
from nexus.tools.vision_tools import PointAt
from nexus.vision.pointing import best_match
from tests.helpers import FakeProvider, make_services

LINES = [{"text": "File  Edit  View", "x": 10, "y": 10, "w": 300, "h": 30},
         {"text": "Export As...", "x": 2400, "y": 1500, "w": 200, "h": 40},
         {"text": "Export", "x": 2600, "y": 80, "w": 120, "h": 40},
         {"text": "Settings", "x": 20, "y": 1700, "w": 160, "h": 40}]


def test_best_match():
    assert best_match(LINES, "export")["text"] == "Export"
    assert best_match(LINES, "setings")["text"] == "Settings"
    assert best_match(LINES, "render") is None


def test_point_at_scales_and_publishes(monkeypatch):
    s = make_services(FakeProvider([]))
    s.config.vision.capture_permission = "allow"

    class Cap:
        path = "/x.png"
        window_title = ""

        def discard(self):
            pass

    class P:
        can_capture = (True, "")

        def looks_sensitive(self, t):
            return False

        async def focused_title(self):
            return "editor"

        async def capture(self, target):
            return Cap()

        async def ocr(self, path):
            return LINES

    class D:
        available = True

        async def monitors(self):
            return [{"name": "eDP-1", "focused": True, "scale": 2, "x": 0, "y": 0}]

    s.perception, s.desktop = P(), D()
    seen = []
    s.bus.subscribe("ui.point", lambda e: seen.append(e.payload))
    res = asyncio.run(PointAt().run(PointAt.Args(target="export"), ToolContext(services=s, interactive=True)))
    assert res.ok and "top right" in res.summary, res.summary
    assert seen == [{"monitor": "eDP-1", "x": 1300, "y": 40, "w": 60, "h": 20, "label": "Export"}]
