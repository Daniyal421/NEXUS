"""Rename the assistant by voice or chat: "call yourself Friday", "also answer to Jay"."""
from __future__ import annotations

from typing import Literal

from pydantic import Field

from nexus.security.policy import Assessment, RiskLevel
from nexus.tools.base import Tool, ToolArgs, ToolResult


class AssistantName(Tool):
    name = "assistant_name"
    description = ("Change what the assistant is called and answers to. action 'rename' gives it a new name (its wake "
                   "word too); 'add' makes it also answer to another name; 'remove' stops answering to one; "
                   "'status' says its name(s). Only when the user clearly asks to rename you.")
    category = "system"
    risk = RiskLevel.REVERSIBLE
    keywords = ("rename", "name", "call", "nickname", "wake")

    class Args(ToolArgs):
        action: Literal["rename", "add", "remove", "status"] = "status"
        name: str = Field("", max_length=24, description="the new name, or the extra name to add / remove")

    def assess(self, args, s):
        if args.action == "status":
            return Assessment(RiskLevel.READ_ONLY, "reads its name")
        return Assessment(RiskLevel.REVERSIBLE, "changes the assistant's name and wake word (saved; say it again to undo)")

    def describe(self, args):
        return {"rename": f"rename yourself to {args.name}", "add": f"also answer to {args.name}",
                "remove": f"stop answering to {args.name}", "status": "say your name"}[args.action]

    async def run(self, args, ctx):
        from nexus.companion import naming

        s = ctx.services
        if args.action == "status":
            return ToolResult.success(naming.describe(s))
        if not args.name.strip():
            return ToolResult.failure("Which name?")
        try:
            if args.action == "rename":
                old = s.config.general.assistant_name
                new = await naming.rename(s, name=args.name)
                msg = f"Done: I'm {new} now (was {old}). Say \"{new}\" to wake me."
            elif args.action == "add":
                await naming.rename(s, add=[args.name])
                msg = f"Okay, I'll answer to {naming.clean(args.name)} too. " + naming.describe(s)
            else:
                await naming.rename(s, remove=[args.name])
                msg = f"I won't answer to {args.name.strip()} any more. " + naming.describe(s)
        except ValueError as exc:
            return ToolResult.failure(f"Can't do that: {exc}")
        if s.config.voice.wakeword.engine == "openwakeword":
            msg += " (The voice wake model is fixed; set the wake engine to keyword to wake me by name.)"
        return ToolResult.success(msg, {"name": s.config.general.assistant_name, "also": list(s.config.general.also_called)})
