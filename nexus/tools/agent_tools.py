"""Start and control agent runs from chat or voice ("work on this in the background: …")."""
from __future__ import annotations

from typing import Literal

from pydantic import Field

from nexus.security.policy import Assessment, RiskLevel
from nexus.tools.base import Tool, ToolArgs, ToolResult


def _engine(s):
    return s.extras.get("agent")


class AgentTask(Tool):
    name = "agent_task"
    description = ("Hand a multi-step goal to agent mode, which plans it and works through it in the background with "
                   "tools while the user carries on, showing the plan and live progress in the panel: 'research the "
                   "best budget mechanical keyboards and save a summary to my notes', 'go through my Downloads and "
                   "sort them into folders'. Only for goals of several steps; do simple things directly.")
    category = "planning"
    risk = RiskLevel.REVERSIBLE
    keywords = ("agent", "background", "autonomously", "yourself")

    class Args(ToolArgs):
        goal: str = Field(min_length=5, max_length=600, description="the whole goal in the user's words, with every detail")

    def available(self, s):
        return (_engine(s) is not None, "agent mode isn't running")

    def describe(self, args):
        return f"agent: {args.goal[:120]}"

    async def run(self, args, ctx):
        try:
            run = await _engine(ctx.services).start(args.goal)
        except RuntimeError as exc:
            return ToolResult.failure(str(exc))
        return ToolResult.success(f"Agent run {run.id} started; the plan and progress are in the panel's Agent page. "
                                  "Risky steps will still ask for approval.", {"id": run.id})


class AgentControl(Tool):
    name = "agent_control"
    description = "Pause, resume, stop or check agent runs ('pause the agent', 'stop that task', 'how is the agent doing?')."
    category = "planning"
    risk = RiskLevel.REVERSIBLE
    keywords = ("agent",)

    class Args(ToolArgs):
        action: Literal["status", "pause", "resume", "stop"] = "status"
        id: str = Field("", max_length=20, description="run id; empty = the most recent active run")

    def available(self, s):
        return (_engine(s) is not None, "agent mode isn't running")

    def assess(self, args, s):
        return Assessment(RiskLevel.READ_ONLY if args.action == "status" else RiskLevel.REVERSIBLE, f"agent {args.action}")

    async def run(self, args, ctx):
        eng = _engine(ctx.services)
        runs = eng.list()
        target = next((r for r in runs if r.id == args.id), None) if args.id else next(iter(eng.active()), None)
        if args.action == "status":
            if not runs:
                return ToolResult.success("No agent runs yet")
            lines = []
            for r in runs[:4]:
                done = sum(1 for st in r.steps if st.state == "done")
                current = next((st.text for st in r.steps if st.state == "running"), "")
                lines.append(f"{r.id} [{r.state}] {r.goal[:80]} ({done}/{len(r.steps)} steps)" + (f", now: {current[:80]}" if current else ""))
            return ToolResult.success("; ".join(lines))
        if target is None:
            return ToolResult.failure("no active agent run" + (f" with id {args.id}" if args.id else ""))
        ok = await getattr(eng, args.action)(target.id)
        return ToolResult.success(f"Agent run {target.id}: {args.action}") if ok else ToolResult.failure(f"can't {args.action} it now ({target.state})")
