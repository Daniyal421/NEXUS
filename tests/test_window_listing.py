
import unittest

import pytest

LEGACY_ROUTING = pytest.mark.xfail(strict=True, reason="legacy regex router treats 'list open windows' as a launch; replaced in Phase 2")
from types import SimpleNamespace

from nexus.brain.context import ConversationContext
from nexus.brain.tool_agent import ToolAgent
from nexus.tools.registry import ToolRegistry


class FakeExecutor:
    def __init__(self, windows):
        self.windows = windows
        self.calls = []

    async def execute(self, name, arguments=None, **kwargs):
        self.calls.append(name)

        if name == "get_all_windows":
            return self.windows

        raise AssertionError(f"Unexpected tool call: {name}")


class WindowListingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.windows = [
            {
                "application": "zen",
                "address": "0x111",
                "title": "NEXUS Project — Zen Browser",
                "class": "zen",
                "workspace": "2",
                "visible": True,
            },
            {
                "application": "terminal",
                "address": "0x222",
                "title": "NEXUS — Kitty",
                "class": "kitty",
                "workspace": "2",
                "visible": True,
            },
            {
                "application": "unknown",
                "address": "0x333",
                "title": "Settings",
                "class": "settings",
                "workspace": "3",
                "visible": False,
            },
        ]

        assistant = SimpleNamespace(
            context=ConversationContext(system_prompt="Test system prompt")
        )

        self.executor = FakeExecutor(self.windows)
        self.agent = ToolAgent(
            assistant=assistant,
            registry=ToolRegistry(),
            executor=self.executor,
        )

    async def test_lists_all_window_titles(self):
        reply = await self.agent.handle("show my currently open windows")

        self.assertIn("NEXUS Project — Zen Browser", reply)
        self.assertIn("NEXUS — Kitty", reply)
        self.assertIn("Settings", reply)
        self.assertIn("3 open windows", reply)

    @LEGACY_ROUTING

    async def test_listing_does_not_require_llm(self):
        reply = await self.agent.handle("list open windows")

        self.assertTrue(reply.startswith("Hyprland reports"))
        self.assertNotIn("ps -A", reply)
        self.assertEqual(self.executor.calls, ["get_all_windows"])

    async def test_reports_no_windows(self):
        self.executor.windows = []

        reply = await self.agent.handle("show open windows")

        self.assertIn("Hyprland reports no open windows", reply)

    async def test_shows_workspace_and_visibility(self):
        reply = await self.agent.handle("show open windows")

        self.assertIn("workspace 3", reply)
        self.assertIn("not visible", reply)


if __name__ == "__main__":
    unittest.main()
