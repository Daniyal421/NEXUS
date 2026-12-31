"""Commitments: promises with a time get one reminder offer; questions and explicit reminders don't."""
from __future__ import annotations

import asyncio

from nexus.companion.commitments import detect
from nexus.core.orchestrator import Orchestrator
from nexus.tools.builtin import build_registry
from tests.helpers import FakeProvider, make_services


def test_detects_promises_with_a_time():
    assert detect("I'll send Alex the draft tomorrow") == {"what": "send Alex the draft", "when": "tomorrow"}
    assert detect("ugh I need to call the dentist on monday")["what"] == "call the dentist"
    assert detect("I have to submit the form in 2 days")["when"] == "in 2 days"
    for not_one in ("I'll be there tomorrow", "remind me to buy milk tomorrow", "what should I do tomorrow?",
                    "I think I'll sleep tomorrow", "i'll go to bed tonight", "I'll send it"):
        assert detect(not_one) is None, not_one


def test_reply_offers_a_reminder_once():
    async def go():
        s = make_services(FakeProvider(["Sounds good.", "Sure."]))
        await s.models.refresh()
        o = Orchestrator(s, build_registry([]))
        first = await o.submit("I'll send Alex the draft tomorrow")
        again = await o.submit("I'll send Alex the draft tomorrow")
        return first.text, again.text

    first, again = asyncio.run(go())
    assert first.endswith("Shall I remind you to send Alex the draft tomorrow?")
    assert "remind" not in again
