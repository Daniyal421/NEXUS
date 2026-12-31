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


class ScheduleAgent(Tool):
    name = "schedule_agent"
    description = ("Schedule an agent goal to run by itself later or regularly: kind once (time 'YYYY-MM-DD HH:MM'), "
                   "daily / weekdays (time 'HH:MM'), weekly (day mon…sun + time) or hourly (every_hours). action "
                   "'list' shows them, 'remove' deletes one by id. Always asks the user first.")
    category = "automation"
    risk = RiskLevel.SENSITIVE
    keywords = ("agent", "schedule", "every")

    class Args(ToolArgs):
        action: Literal["add", "list", "remove"] = "add"
        goal: str = Field("", max_length=600)
        kind: Literal["once", "daily", "weekdays", "weekly", "hourly"] = "daily"
        time: str = Field("09:00", max_length=16)
        day: str = Field("", max_length=3)
        every_hours: int = Field(1, ge=1, le=24)
        id: str = Field("", max_length=12)

    def available(self, s):
        return (s.extras.get("agent_schedules") is not None, "agent scheduling isn't running")

    def assess(self, args, s):
        if args.action == "list":
            return Assessment(RiskLevel.READ_ONLY, "lists scheduled agent tasks")
        if args.action == "remove":
            return Assessment(RiskLevel.REVERSIBLE, "removes a scheduled agent task")
        return Assessment(RiskLevel.SENSITIVE, "creates background work that runs by itself on a schedule")

    def describe(self, args):
        if args.action != "add":
            return f"scheduled agents: {args.action} {args.id}".strip()
        from nexus.agent.schedule import Schedule

        return "schedule agent " + Schedule(args.goal, args.kind, args.time, args.day.lower(), args.every_hours).describe()

    async def run(self, args, ctx):
        if not ctx.interactive:
            return ToolResult.failure("only the user can create scheduled agent tasks")
        sched = ctx.services.extras["agent_schedules"]
        if args.action == "list":
            items = sched.snapshot()
            return ToolResult.success("; ".join(f"{i['id']}: {i['text']}" for i in items) or "No scheduled agent tasks")
        if args.action == "remove":
            ok = await sched.remove(args.id)
            return ToolResult.success("Removed") if ok else ToolResult.failure(f"no scheduled task {args.id!r}")
        if len(args.goal.strip()) < 5:
            return ToolResult.failure("what should the agent do?")
        try:
            sch = await sched.add(args.goal, args.kind, args.time, args.day.lower(), args.every_hours)
        except (ValueError, RuntimeError) as exc:
            return ToolResult.failure(str(exc))
        return ToolResult.success(f"Scheduled ({sch.id}): {sch.describe()}. It's on the Agent page, where you can remove it.")


class Skills(Tool):
    name = "skills"
    description = ("Agent skills (reusable how-tos in SKILL.md format): 'save' the last successful agent run as a skill "
                   "(name it), 'list', 'run' one by name (starts an agent with its steps), 'delete', or 'import' a "
                   "SKILL.md file or folder the user points to (they approve it after seeing it).")
    category = "planning"
    risk = RiskLevel.REVERSIBLE
    keywords = ("skill", "skills")

    class Args(ToolArgs):
        action: Literal["list", "save", "run", "delete", "import"] = "list"
        name: str = Field("", max_length=64)
        path: str = Field("", max_length=400, description="import: the SKILL.md file or its folder")
        goal: str = Field("", max_length=600, description="run: extra details for this run")

    def available(self, s):
        return (_engine(s) is not None, "agent mode isn't running")

    def assess(self, args, s):
        if args.action == "import":
            s.policy.guard.resolve(args.path)
            return Assessment(RiskLevel.SENSITIVE, "adds an outside skill the agent's planner will read")
        if args.action == "delete":
            return Assessment(RiskLevel.SENSITIVE, "deletes a saved skill")
        return Assessment(RiskLevel.REVERSIBLE if args.action != "list" else RiskLevel.READ_ONLY, f"skills: {args.action}")

    def preview(self, args, s):
        if args.action != "import":
            return ""
        from pathlib import Path

        p = s.policy.guard.resolve(args.path)
        p = p / "SKILL.md" if p.is_dir() else p
        try:
            return p.read_text(encoding="utf-8", errors="replace")[:4000]
        except OSError:
            return ""

    async def run(self, args, ctx):
        eng = _engine(ctx.services)
        store = eng.skills
        if args.action == "list":
            items = store.all()
            return ToolResult.success("; ".join(f"{k.name} ({k.source}): {k.description}" for k in items) or "No skills saved yet")
        if args.action == "save":
            run = next((r for r in eng.list() if r.state == "done"), None)
            if run is None:
                return ToolResult.failure("no successful agent run to save yet")
            sk = store.learn(args.name or run.goal[:40], run.goal, [st.text for st in run.steps])
            return ToolResult.success(f"Saved skill “{sk.name}” ({len(run.steps)} steps)")
        if args.action == "delete":
            return ToolResult.success("Deleted") if store.delete(args.name) else ToolResult.failure(f"no skill called {args.name!r}")
        if args.action == "import":
            try:
                sk = store.import_file(ctx.services.policy.guard.resolve(args.path))
            except (OSError, ValueError) as exc:
                return ToolResult.failure(f"couldn't import it: {exc}")
            return ToolResult.success(f"Imported skill “{sk.name}”: {sk.description} (only its text is used; no scripts run)")
        sk = store.get(args.name) or store.match(args.name, 1)
        if sk is None:
            return ToolResult.failure(f"no skill called {args.name!r}")
        goal = sk.description + (f". {args.goal}" if args.goal else "")
        try:
            run = await eng.start(goal, source=f"skill:{sk.name}", skill_hint=f"Skill “{sk.name}”: {sk.description}\n{sk.body}")
        except RuntimeError as exc:
            return ToolResult.failure(str(exc))
        return ToolResult.success(f"Running skill “{sk.name}” as agent run {run.id}")
