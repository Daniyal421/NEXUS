"""Approval categories: classified from tool + arguments, and they always ask."""
from __future__ import annotations

import asyncio

from nexus.ai.provider import ToolCall
from nexus.core.events import EventType
from nexus.security.categories import categorize
from nexus.security.policy import RiskLevel
from nexus.tools.base import Tool, ToolContext, ToolResult
from nexus.tools.executor import ToolExecutor
from nexus.tools.registry import ToolRegistry
from tests.helpers import FakeProvider, make_services


def test_categorize():
    assert categorize("run_command", {"command": "sudo pacman -S htop"}) == {"privileged", "install"}
    assert categorize("run_command", {"command": "pacman -Ss htop"}) == set()
    assert categorize("run_command", {"command": "pip install requests"}) == {"install"}
    assert categorize("run_command", {"command": "rm notes.txt"}) == {"delete"}
    assert categorize("run_command", {"command": "systemctl status nginx"}) == set()
    assert categorize("run_command", {"command": "systemctl restart nginx"}) == {"system"}
    assert categorize("run_command", {"command": "ufw allow 22"}) == {"firewall"}
    assert categorize("delete_path", {"path": "x"}) == {"delete"}
    assert categorize("send_email", {}) == {"send"}
    assert categorize("browser_click", {}, "clicks “Place order” on amazon.com — this may send, buy, post or delete something") == {"spend"}
    assert categorize("browser_click", {}, "clicks “Next” on example.com") == set()


def test_category_actions_always_ask_even_when_auto_approved_or_preapproved():
    class Remove(Tool):
        name = "run_command"
        description = "x"
        risk = RiskLevel.READ_ONLY

        from nexus.tools.base import ToolArgs as _A

        class Args(_A):
            command: str

        def assess(self, args, s):
            from nexus.security.policy import Assessment
            return Assessment(RiskLevel.READ_ONLY, "read-only")

        async def run(self, args, ctx):
            return ToolResult.success("ran")

    s = make_services(FakeProvider([]), security__auto_approve_level=3)
    reg = ToolRegistry()
    reg.register(Remove())
    verdicts = []
    s.bus.subscribe(EventType.TOOL_REQUESTED, lambda e: verdicts.append(e.payload["verdict"]))

    async def go():
        ex = ToolExecutor(reg, s)
        r1 = await ex.execute(ToolCall("run_command", {"command": "ls"}), ToolContext(services=s, interactive=False))
        r2 = await ex.execute(ToolCall("run_command", {"command": "rm -r build"}),
                              ToolContext(services=s, interactive=False, preapproved=frozenset({"run_command"})))
        return r1, r2

    r1, r2 = asyncio.run(go())
    assert r1.ok and not r2.ok and verdicts == ["allow", "ask"]


def test_ringing_the_phone_is_not_sending():
    assert categorize("phone", {"action": "ring"}, sends_out=True) == set()
    assert categorize("phone", {"action": "share", "target": "x"}, sends_out=True) == {"send"}
