
import asyncio
import unittest

from nexus.core.event_bus import EventBus
from nexus.core.events import Event
from nexus.core.permissions import PermissionLevel, is_action_allowed


class EventBusTests(unittest.TestCase):
    def test_event_reaches_subscriber(self):
        async def scenario():
            bus = EventBus()
            received = []

            async def handler(event):
                received.append(event)

            bus.subscribe("test.event", handler)
            event = Event("test.event", {"value": 42})

            await bus.publish(event)

            self.assertEqual(received, [event])

        asyncio.run(scenario())

    def test_wildcard_receives_events(self):
        async def scenario():
            bus = EventBus()
            received = []

            async def handler(event):
                received.append(event.name)

            bus.subscribe("*", handler)
            await bus.publish(Event("alpha"))
            await bus.publish(Event("beta"))

            self.assertEqual(received, ["alpha", "beta"])

        asyncio.run(scenario())


class PermissionTests(unittest.TestCase):
    def test_safe_action_is_allowed(self):
        self.assertTrue(
            is_action_allowed(PermissionLevel.SAFE)
        )

    def test_confirmation_required(self):
        self.assertFalse(
            is_action_allowed(PermissionLevel.CONFIRM)
        )
        self.assertTrue(
            is_action_allowed(PermissionLevel.CONFIRM, confirmed=True)
        )

    def test_blocked_action_stays_blocked(self):
        self.assertFalse(
            is_action_allowed(PermissionLevel.BLOCKED, confirmed=True)
        )


if __name__ == "__main__":
    unittest.main()

