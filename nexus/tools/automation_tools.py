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
        "Create an automation routine. trigger.type: time (at='HH:MM', days=['mon',…]), interval (every_minutes), "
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
