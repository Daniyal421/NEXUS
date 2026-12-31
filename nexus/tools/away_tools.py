"""Away mode by voice or chat: "I'm heading out", "go into away mode", "I'm back"."""
from __future__ import annotations

from typing import Literal

from nexus.security.policy import Assessment, RiskLevel
from nexus.tools.base import Tool, ToolArgs, ToolResult


class AwayModeTool(Tool):
    name = "away_mode"
    description = ("Away mode: the laptop goes to minimum power (power-saver, screen dimmed and locked, mic off, kept awake) "
                   "while NEXUS and agents keep running for the phone app. 'on' when the user is leaving the laptop, "
                   "'off' when they're back, 'status' for battery and power draw.")
    category = "system"
    risk = RiskLevel.REVERSIBLE
    keywords = ("away mode", "heading out", "leaving", "i'm back", "power saving", "battery", "low power")

    class Args(ToolArgs):
        action: Literal["on", "off", "status"] = "on"

    def available(self, s):
        return (s.extras.get("away") is not None, "Away mode isn't running")

    def assess(self, args, s):
        if args.action == "status":
            return Assessment(RiskLevel.READ_ONLY, "reads the battery and power draw")
        return Assessment(RiskLevel.REVERSIBLE, "changes the power profile and screen until you're back (all restored)")

    def describe(self, args):
        return {"on": "turn on Away mode", "off": "turn off Away mode", "status": "check battery and power"}[args.action]

    async def run(self, args, ctx):
        from nexus.companion.away import power_status

        mode = ctx.services.extras["away"]
        if args.action == "status":
            p = power_status()
            parts = []
            if p["battery"] is not None:
                parts.append(f"battery {p['battery']}%" + (" (charging)" if p["charging"] else ""))
            if p["watts"]:
                parts.append(f"drawing {p['watts']} W")
            if p["profile"]:
                parts.append(f"{p['profile']} profile")
            parts.append("Away mode is on" if mode.on else "Away mode is off")
            return ToolResult.success(", ".join(parts), {"power": p, "away": mode.info()})
        if args.action == "on":
            srv = ctx.services.extras.get("remote")
            started = await mode.enter(by="voice")
            reach = (" You can reach me from the NEXUS app on your phone." if srv is not None
                     else " The phone app isn't set up yet (nexus --setup-phone), so I'll just keep working here.")
            return ToolResult.success(("Away mode on: " + ", ".join(mode.steps) + "." if started else "Away mode was already on.") + reach,
                                      mode.info())
        left = await mode.leave(by="voice")
        return ToolResult.success("Away mode off; everything's back as it was." if left else "Away mode wasn't on.")
