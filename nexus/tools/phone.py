"""The user's phone through KDE Connect: is it connected, its battery, and recent texts.

Ringing, pinging and sending things live in the `phone` tool (nexus.tools.devices).
Texts come from the phone's notifications that KDE Connect mirrors to the desktop; NEXUS
keeps those in memory only, with one-time codes hidden.
"""
from __future__ import annotations

import re
import shutil

from pydantic import Field

from nexus.security.policy import RiskLevel
from nexus.tools.base import Tool, ToolArgs, ToolResult

NOT_PAIRED = ("No phone is connected through KDE Connect. Install KDE Connect on the phone, put it on the same "
              "Wi-Fi, open the app and pair with this laptop (it shows up by name).")
_MIRRORED = re.compile(r"kde ?connect", re.I)  # KDE Connect posts the phone's notifications under its own name


class PhoneTool(Tool):
    category = "system"
    risk = RiskLevel.READ_ONLY

    def available(self, s):
        return (True, "") if shutil.which("kdeconnect-cli") else (False, "KDE Connect (kdeconnect-cli) is not installed")


class PhoneStatus(PhoneTool):
    name = "phone_status"
    description = "Whether the user's phone is connected (KDE Connect) and its battery."

    async def run(self, args, ctx):
        from nexus.companion.briefing import phone_battery
        from nexus.tools.devices import _phone_id

        dev, name = await _phone_id()
        if dev is None:
            return ToolResult.success(NOT_PAIRED)
        b = await phone_battery()
        if b:
            return ToolResult.success(f"{name} is connected, battery {b['percent']}%" + (" and charging" if b["charging"] else ""), b)
        return ToolResult.success(f"{name} is connected.", {"device": name})


class PhoneMessages(PhoneTool):
    name = "phone_messages"
    description = ("Recent texts and messages from the user's phone ('read my last text', 'did anyone text me?'), "
                   "from the phone notifications KDE Connect shows on the laptop.")

    class Args(ToolArgs):
        hours: float = Field(12, gt=0, le=72)
        count: int = Field(5, ge=1, le=20)

    async def run(self, args, ctx):
        listener = ctx.services.extras.get("listener")
        if listener is None:
            return ToolResult.failure("NEXUS isn't listening to notifications (companion.listen_to_notifications is off).")
        items = [n for n in listener.since(args.hours * 3600) if _MIRRORED.search(n.app)]
        if not items:
            from nexus.tools.devices import _phone_id

            dev, name = await _phone_id()
            if dev is None:
                return ToolResult.success("No phone messages. " + NOT_PAIRED)
            return ToolResult.success(f"No messages from {name} in the last {args.hours:g} hours "
                                      "(only ones that arrived while NEXUS was running are known).")
        lines = [n.line() for n in items[-args.count:]]
        return ToolResult.success(f"{len(items)} phone notification(s), latest last", {"messages": lines})
