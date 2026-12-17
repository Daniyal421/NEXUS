"""Memory and planning tools exposed to the model."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from nexus.memory.manager import MemoryError_
from nexus.security.policy import RiskLevel
from nexus.tools.base import Tool, ToolArgs, ToolResult


def _mem(s) -> tuple[bool, str]:
    return (s.memory is not None and s.config.memory.enabled, "memory is disabled")


class Remember(Tool):
    name = "remember"
    description = "Save a durable fact or preference about the user or their projects for future sessions."
    category = "memory"
    risk = RiskLevel.REVERSIBLE

    class Args(ToolArgs):
        content: str = Field(min_length=3, max_length=500, description="Third-person fact, e.g. 'User's main project is NEXUS in ~/NEXUS'")
        kind: Literal["fact", "preference", "project"] = "fact"
        project: str | None = None

    def available(self, s):
        return _mem(s)

    async def run(self, args, ctx):
        try:
            m = await ctx.services.memory.add(args.content, kind=args.kind, project=args.project, importance=0.8, source="user")
        except MemoryError_ as exc:
            return ToolResult.failure(str(exc))
        return ToolResult.success(f"Remembered (#{m.id})")


class Recall(Tool):
    name = "search_memory"
    description = "Search long-term memory for facts, preferences, projects and past activity."
    category = "memory"

    class Args(ToolArgs):
        query: str = Field(min_length=2, max_length=300)

    def available(self, s):
        return _mem(s)

    async def run(self, args, ctx):
        hits = await ctx.services.memory.search(args.query, limit=8)
        return ToolResult.success(f"{len(hits)} memories", [{"id": m.id, "kind": m.kind, "content": m.content, "project": m.project, "saved": m.created_at[:10]} for m in hits])


class Forget(Tool):
    name = "forget_memory"
    description = "Delete a memory by id (find ids with search_memory)."
    category = "memory"
    risk = RiskLevel.SENSITIVE

    class Args(ToolArgs):
        memory_id: int = Field(ge=1)

    def available(self, s):
        return _mem(s)

    async def run(self, args, ctx):
        m = await ctx.services.memory.get(args.memory_id)
        if m is None:
            return ToolResult.failure("no such memory")
        await ctx.services.memory.delete(args.memory_id)
        return ToolResult.success(f"Forgot: {m.content}")


class UpdatePlan(Tool):
    name = "update_plan"
    description = "Declare or update the step-by-step plan for a multi-step task so the user can follow progress."
    category = "planning"

    class Args(ToolArgs):
        steps: list[str] = Field(min_length=1, max_length=12)
        current_step: int = Field(0, ge=0, description="Index of the step being worked on now")
        completed_steps: list[int] = Field(default_factory=list)

    def available(self, s):
        return (s.tasks is not None, "task manager unavailable")

    async def run(self, args, ctx):
        if not ctx.task_id:
            return ToolResult.success("Plan noted")
        await ctx.services.tasks.set_plan(ctx.task_id, args.steps, args.current_step, args.completed_steps)
        return ToolResult.success(f"Plan recorded: {len(args.steps)} steps, on step {args.current_step + 1}")
