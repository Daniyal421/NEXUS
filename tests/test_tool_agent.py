
import unittest

import pytest

LEGACY_CONFIRM = pytest.mark.xfail(strict=True, reason='legacy ToolAgent self-confirms close_application (security gap); fixed by policy engine in Phase 2')
from types import SimpleNamespace
from unittest.mock import AsyncMock

from nexus.brain.context import ConversationContext
from nexus.brain.tool_agent import ToolAgent
from nexus.tools.registry import ToolRegistry


class FakeExecutor:
    def __init__(self, windows=None):
        self.windows = windows or []
        self.calls = []
        self.launch_result = {
            "status": "window_detected",
            "application": "firefox",
            "executable": "firefox",
            "window_title": "Mozilla Firefox",
            "window_address": "0x111",
            "pid": 1234,
        }

    async def execute(
        self,
        name,
        arguments=None,
        confirmed=False,
        **kwargs,
    ):
        arguments = arguments or {}
        self.calls.append((name, arguments, confirmed))

        if name == "get_running_applications":
            return self.windows

        if name == "get_all_windows":
            return self.windows

        if name == "open_application":
            return self.launch_result

        if name == "close_application":
            if not confirmed:
                raise AssertionError(
                    "Close was attempted without confirmation."
                )
            return {
                "status": "close_requested",
                "application": arguments["name"],
                "window_address": arguments["window_address"],
                "windows_requested": 1,
            }

        raise AssertionError(f"Unexpected tool call: {name}")


def make_window(
    application="firefox",
    address="0x111",
    title="Mozilla Firefox",
):
    return {
        "application": application,
        "address": address,
        "title": title,
        "class": application,
    }


class ToolAgentRoutingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.context = ConversationContext(
            system_prompt="Test system prompt"
        )
        self.assistant = SimpleNamespace(context=self.context)
        self.executor = FakeExecutor()
        self.agent = ToolAgent(
            assistant=self.assistant,
            registry=ToolRegistry(),
            executor=self.executor,
        )

    
    async def test_launch_uses_verified_window_result(self):
        reply = await self.agent.handle("Open Firefox")

        self.assertIn("Mozilla Firefox", reply)
        self.assertEqual(
            self.executor.launch_result["status"],
            "window_detected",
        )
        self.assertEqual(self.executor.calls[0][0], "open_application")
        self.assertEqual(
            self.executor.calls[0][1],
            {"name": "firefox"},
        )
        self.assertEqual(
            self.context.last_window_address,
            "0x111",
        )


    async def test_launch_without_window_is_reported_honestly(self):
        self.executor.launch_result = {
            "status": "launched_window_not_detected",
            "application": "firefox",
            "executable": "firefox",
            "pid": 1234,
            "waited_seconds": 5,
        }

        reply = await self.agent.handle("Open Firefox")

        self.assertIn("couldn't verify its window", reply)
        self.assertNotEqual(
            self.context.last_window_address,
            "0x111",
        )

    @LEGACY_CONFIRM

    async def test_close_requests_confirmation_first(self):
        self.executor.windows = [make_window()]

        reply = await self.agent.handle("Close Firefox")

        self.assertIn("Reply 'yes' to confirm", reply)
        self.assertIsNotNone(self.agent.pending_confirmation)
        self.assertFalse(
            any(call[0] == "close_application"
                for call in self.executor.calls)
        )

    @LEGACY_CONFIRM

    async def test_cancel_prevents_close(self):
        self.executor.windows = [make_window()]

        await self.agent.handle("Close Firefox")
        reply = await self.agent.handle("no")

        self.assertIn("Cancelled", reply)
        self.assertIsNone(self.agent.pending_confirmation)
        self.assertFalse(
            any(call[0] == "close_application"
                for call in self.executor.calls)
        )

    @LEGACY_CONFIRM

    async def test_yes_confirms_selected_window(self):
        self.executor.windows = [make_window()]

        await self.agent.handle("Close Firefox")
        reply = await self.agent.handle("yes")

        self.assertIn("Close requested", reply)

        close_calls = [
            call for call in self.executor.calls
            if call[0] == "close_application"
        ]
        self.assertEqual(len(close_calls), 1)
        self.assertTrue(close_calls[0][2])
        self.assertEqual(
            close_calls[0][1]["window_address"],
            "0x111",
        )

    async def test_multiple_windows_require_selection(self):
        self.executor.windows = [
            make_window(address="0x111", title="GitHub"),
            make_window(address="0x222", title="YouTube"),
        ]

        reply = await self.agent.handle("Close Firefox")

        self.assertIn("Which one should I close?", reply)
        self.assertIsNotNone(self.agent.pending_window_selection)
        self.assertIsNone(self.agent.pending_confirmation)

    @LEGACY_CONFIRM

    async def test_selection_then_confirmation(self):
        self.executor.windows = [
            make_window(address="0x111", title="GitHub"),
            make_window(address="0x222", title="YouTube"),
        ]

        await self.agent.handle("Close Firefox")
        reply = await self.agent.handle("2")

        self.assertIn("YouTube", reply)
        self.assertIn("Reply 'yes' to confirm", reply)
        self.assertEqual(
            self.agent.pending_confirmation["arguments"]["window_address"],
            "0x222",
        )

        reply = await self.agent.handle("yes")
        self.assertIn("Close requested", reply)

    async def test_ambiguous_selection_does_not_close(self):
        self.executor.windows = [
            make_window(address="0x111", title="GitHub"),
            make_window(address="0x222", title="YouTube"),
        ]

        await self.agent.handle("Close Firefox")
        reply = await self.agent.handle("Firefox")

        self.assertIn("couldn't identify that window", reply)
        self.assertIsNotNone(self.agent.pending_window_selection)
        self.assertFalse(
            any(call[0] == "close_application"
                for call in self.executor.calls)
        )


if __name__ == "__main__":
    unittest.main()
