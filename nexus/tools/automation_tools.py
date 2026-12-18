"""Automation, reminders and notification tools."""

from __future__ import annotations

from datetime import datetime, timedelta

from pydantic import Field, ValidationError

from nexus.automation.engine import Action, Routine, Trigger
from nexus.security.policy import Assessment, RiskLevel
from nexus.tools.base import Tool, ToolArgs, ToolResult


def _auto(s) -> tuple[bool, str]:
    return (s.automation is not None and s.config.automation.enabled, "automation is disabled")


class CreateRoutine(Tool):
    name = "create_routine"
    description = (
        "Create an automation routine (for 'when I say …' use create_voice_routine instead). trigger.type: time (at='HH:MM', days=['mon',…]), interval (every_minutes), "
        "once (at='YYYY-MM-DDTHH:MM'), event (event='task.updated'|'desktop.openwindow'…, contains), phrase (phrase='focus mode'), "
        "file_change (path), service_down (url|process_name|systemd_user_unit). actions: list of {tool, arguments} | {notify} | {say} | {prompt}."
    )
    category = "automation"
    risk = RiskLevel.SENSITIVE
    Args = Routine

    def available(self, s):
        return _auto(s)

    def assess(self, args, s):
        s.automation.validate_safety(args)
        return Assessment(RiskLevel.SENSITIVE, "creates background automation; approving also allows its listed tools to run unattended")

    def describe(self, args):
        return f"routine '{args.name}': {args.summary()}"

    async def run(self, args, ctx):
        try:
            rid = await ctx.services.automation.save(args, created_by="assistant")
        except (ValueError, ValidationError) as exc:
            return ToolResult.failure(str(exc))
        return ToolResult.success(f"Routine #{rid} '{args.name}' created: {args.summary()}")


STEP_PROMPT = """You turn ONE step of a routine into exactly ONE tool call.
Use only the tools given and fill in every argument the step implies (e.g. "pause the music" → action "pause";
"mute notifications" → muted true). Opening a program or app (kitty, zen, spotify, terminal) is open_application;
only websites use open_url, and only files or folders use open_path. Call the tool; don't reply with text."""
NOT_IN_ROUTINES = {"create_routine", "create_voice_routine", "delete_routine", "set_routine_enabled", "run_routine", "list_routines"}


class CreateVoiceRoutine(Tool):
    name = "create_voice_routine"
    description = ("Make a routine that runs when the user says a phrase, e.g. 'when I say goodnight, lock the screen and "
                   "pause music'. Give the phrase and the steps in plain words, one action per step; NEXUS works out the "
                   "exact actions and asks the user to approve them.")
    category = "automation"
    risk = RiskLevel.READ_ONLY  # it only plans; saving goes through create_routine and its approval
    timeout = 120.0

    class Args(ToolArgs):
        phrase: str = Field(min_length=2, max_length=60, description="What the user will say, e.g. 'goodnight'")
        steps: list[str] = Field(min_length=1, max_length=8, description="One plain-English action per item, in order")

    def available(self, s):
        return _auto(s)

    def describe(self, args):
        return f"plan a routine for {args.phrase!r}"

    async def resolve_step(self, step: str, s, orch) -> Action | None:
        from nexus.ai.provider import ChatMessage, collect

        tools = [t for t in orch.selector.select(step, orch.registry.available(s, set(s.config.tools.disabled)))
                 if t.name not in NOT_IN_ROUTINES]
        if not tools:
            return None
        for _ in range(2):
            out = await collect(s.models.provider.stream_chat(
                s.models.active, [ChatMessage("system", STEP_PROMPT), ChatMessage("user", step)],
                tools=[t.schema() for t in tools], options=s.models.options(temperature=0.1, max_output_tokens=200)))
            for call in out.tool_calls[:1]:
                tool = orch.registry.get(call.name)
                if tool is None or call.name in NOT_IN_ROUTINES:
                    continue
                try:
                    args = tool.Args.model_validate(call.arguments)
                except ValidationError:
                    continue
                return Action(tool=call.name, arguments=args.model_dump(exclude_none=True, exclude_defaults=True))
        return None

    async def run(self, args, ctx):
        from nexus.ai.provider import ToolCall

        s = ctx.services
        orch = s.automation.orchestrator
        if orch is None:
            return ToolResult.failure("automation isn't ready yet")
        phrase = args.phrase.strip().strip(".!?\"'").lower()
        actions, missed = [], []
        for step in args.steps:
            action = await self.resolve_step(step, s, orch)
            (actions.append(action) if action else missed.append(step))
        if missed:
            return ToolResult.failure("Couldn't turn these steps into actions: " + "; ".join(missed)
                                      + ". Ask the user to rephrase them or drop them.")
        try:
            routine = Routine(name=phrase.capitalize()[:80], description=f"When you say {phrase!r}",
                              trigger=Trigger(type="phrase", phrase=phrase), actions=actions)
            s.automation.validate_safety(routine)
        except (ValueError, ValidationError) as exc:
            return ToolResult.failure(f"That routine isn't allowed: {exc}")
        # saving is create_routine's job, so it gets the normal approval prompt with the exact actions
        return await orch.executor.execute(ToolCall("create_routine", routine.model_dump(exclude_none=True)), ctx)


class ListRoutines(Tool):
    name = "list_routines"
    description = "List automation routines with their triggers, actions and whether they are enabled."
    category = "automation"

    def available(self, s):
        return _auto(s)

    async def run(self, args, ctx):
        rows = await ctx.services.automation.list()
        return ToolResult.success(f"{len(rows)} routines", [{"id": r["id"], "name": r["name"], "enabled": bool(r["enabled"]), "summary": r["summary"], "last_run": r["last_run"]} for r in rows])


class SetRoutineEnabled(Tool):
    name = "set_routine_enabled"
    description = "Pause or resume a routine."
    category = "automation"
    risk = RiskLevel.REVERSIBLE

    class Args(ToolArgs):
        routine_id: int = Field(ge=1)
        enabled: bool

    def available(self, s):
        return _auto(s)

    async def run(self, args, ctx):
        ok = await ctx.services.automation.set_enabled(args.routine_id, args.enabled)
        return ToolResult.success(f"Routine #{args.routine_id} {'enabled' if args.enabled else 'paused'}") if ok else ToolResult.failure("no such routine")


class DeleteRoutine(Tool):
    name = "delete_routine"
    description = "Delete a routine."
    category = "automation"
    risk = RiskLevel.SENSITIVE

    class Args(ToolArgs):
        routine_id: int = Field(ge=1)

    def available(self, s):
        return _auto(s)

    async def run(self, args, ctx):
        ok = await ctx.services.automation.delete(args.routine_id)
        return ToolResult.success(f"Deleted routine #{args.routine_id}") if ok else ToolResult.failure("no such routine")


class RunRoutine(Tool):
    name = "run_routine"
    description = "Run a routine now."
    category = "automation"
    risk = RiskLevel.REVERSIBLE

    class Args(ToolArgs):
        routine_id: int = Field(ge=1)

    def available(self, s):
        return _auto(s)

    async def run(self, args, ctx):
        ok, summary = await ctx.services.automation.run(args.routine_id, interactive=True)
        return ToolResult(ok, summary or "ran", None, None if ok else summary)


class SetReminder(Tool):
    name = "set_reminder"
    description = "Remind the user later with a notification. Give either in_minutes or at ('HH:MM' today/tomorrow, or 'YYYY-MM-DDTHH:MM')."
    category = "automation"
    risk = RiskLevel.REVERSIBLE

    class Args(ToolArgs):
        message: str = Field(min_length=1, max_length=300)
        in_minutes: float | None = Field(None, gt=0, le=60 * 24 * 30)
        at: str | None = None
        speak: bool = False

    def available(self, s):
        return _auto(s)

    async def run(self, args, ctx):
        now = datetime.now()
        if args.in_minutes:
            when = now + timedelta(minutes=args.in_minutes)
        elif args.at:
            try:
                if len(args.at) <= 5:
                    hh, mm = map(int, args.at.split(":"))
                    when = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
                    if when <= now:
                        when += timedelta(days=1)
                else:
                    when = datetime.fromisoformat(args.at)
            except ValueError:
                return ToolResult.failure("at must be HH:MM or YYYY-MM-DDTHH:MM")
        else:
            return ToolResult.failure("give in_minutes or at")
        actions = [Action(notify=args.message)] + ([Action(say=args.message)] if args.speak else [])
        routine = Routine(name=f"Reminder {when:%m-%d %H:%M} {args.message[:30]}", trigger=Trigger(type="once", at=when.strftime("%Y-%m-%dT%H:%M")), actions=actions)
        rid = await ctx.services.automation.save(routine, created_by="reminder")
        return ToolResult.success(f"Reminder set for {when:%A %H:%M}", {"routine_id": rid})


class Notify(Tool):
    name = "send_notification"
    description = "Show a desktop notification to the user (local only)."
    category = "notifications"
    risk = RiskLevel.REVERSIBLE

    class Args(ToolArgs):
        title: str = Field(min_length=1, max_length=120)
        body: str = Field("", max_length=1000)
        priority: str = Field("normal", pattern="^(low|normal|high|critical)$")

    def available(self, s):
        return (s.notifications is not None, "notifications unavailable")

    async def run(self, args, ctx):
        rec = await ctx.services.notifications.notify(args.title, args.body, priority=args.priority, source="assistant")
        return ToolResult.success("shown" if rec["delivered"] else "recorded (suppressed by quiet hours/mute)")


class NotificationSettings(Tool):
    name = "set_notifications_muted"
    description = "Mute or unmute notifications (e.g. for focus mode)."
    category = "notifications"
    risk = RiskLevel.REVERSIBLE

    class Args(ToolArgs):
        muted: bool

    async def run(self, args, ctx):
        from nexus.core.config import save_user_settings

        ctx.services.config.notifications.muted = args.muted
        try:
            save_user_settings({"notifications": {"muted": args.muted}})
        except Exception:
            pass
        return ToolResult.success("Notifications muted" if args.muted else "Notifications unmuted")
