"""Validated, policy-checked, time-bounded, audited tool execution."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from nexus.ai.provider import ToolCall
from nexus.core.events import Event, EventType
from nexus.core.state import AssistantState
from nexus.security.approval import ApprovalRequest
from nexus.security.policy import Assessment, PermissionDenied, RiskLevel, Verdict
from nexus.tools.base import ToolContext, ToolResult
from nexus.tools.registry import ToolRegistry

if TYPE_CHECKING:
    from nexus.app.services import Services

log = logging.getLogger("nexus.tools.executor")


def _validation_message(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors()[:5]:
        loc = ".".join(str(x) for x in err.get("loc", ())) or "(arguments)"
        parts.append(f"{loc}: {err.get('msg')}")
    return "Invalid arguments — " + "; ".join(parts)


class ToolExecutor:
    def __init__(self, registry: ToolRegistry, services: "Services") -> None:
        self.registry = registry
        self.services = services

    async def execute(self, call: ToolCall, ctx: ToolContext, *, model_reason: str = "") -> ToolResult:
        s = self.services
        bus = s.bus
        tool = self.registry.get(call.name)
        base = {"tool": call.name, "task_id": ctx.task_id}

        if tool is None:
            return ToolResult.failure(f"Unknown tool {call.name!r}. Use only the tools provided.")

        from nexus.core import offline

        ok, why = tool.available(s)
        if ok and offline.blocked(tool.name):
            ok, why = False, offline.REASON
        if not ok:
            return ToolResult.failure(f"{call.name} is unavailable: {why}")

        arguments = {k: v for k, v in call.arguments.items() if k != "__raw__"}
        if "__raw__" in call.arguments:
            return ToolResult.failure("Arguments were not valid JSON.")
        try:
            args = tool.Args.model_validate(arguments)
        except ValidationError as exc:
            return ToolResult.failure(_validation_message(exc))

        try:
            assessment = tool.assess(args, s)
        except PermissionDenied as exc:
            assessment = Assessment(RiskLevel.DESTRUCTIVE, str(exc))
            s.audit.record(event="denied", tool=call.name, args=arguments, reason=str(exc))
            return ToolResult.failure(f"Denied: {exc}")
        # A tool may raise its class risk for a specific call, never lower it.
        if assessment.level < tool.risk:
            assessment = Assessment(tool.risk, assessment.reason)
        try:
            refined = await asyncio.wait_for(tool.refine(args, s, assessment), 10)
        except PermissionDenied as exc:
            s.audit.record(event="denied", tool=call.name, args=arguments, reason=str(exc))
            return ToolResult.failure(f"Denied: {exc}")
        except Exception as exc:  # live state unavailable: keep the static assessment
            log.debug("refine() failed for %s: %s", call.name, exc)
            refined = assessment
        if refined.level >= assessment.level:
            assessment = refined
        if ctx.tainted and getattr(tool, "sends_out", False) and assessment.level < RiskLevel.DESTRUCTIVE:
            assessment = Assessment(RiskLevel.DESTRUCTIVE, f"{assessment.reason}; NEXUS read outside content (a page, file "
                                                           "or the screen) this turn, so anything it sends out needs your OK")

        from nexus.security import categories as _cats

        cats = _cats.categorize(call.name, arguments, assessment.reason, getattr(tool, "sends_out", False))
        cats &= set(s.config.security.always_ask)
        if cats and assessment.level < RiskLevel.SENSITIVE:
            assessment = Assessment(RiskLevel.SENSITIVE, assessment.reason)
        decision = s.policy.decide(call.name, assessment)
        if cats and decision.verdict == Verdict.ALLOW:  # these always ask, whatever the overrides or auto-approve say
            decision = type(decision)(Verdict.ASK, decision.level, decision.reason)
        summary = tool.describe(args)
        await bus.publish(Event(EventType.TOOL_REQUESTED, {**base, "summary": summary, "level": int(decision.level), "verdict": decision.verdict.value}))

        if decision.verdict == Verdict.DENY:
            s.audit.record(event="denied", tool=call.name, args=arguments, level=int(decision.level), reason=decision.reason)
            return ToolResult.failure(f"Denied by policy: {decision.reason}")

        if decision.verdict == Verdict.ASK:
            if not ctx.interactive and call.name in ctx.preapproved and decision.level < RiskLevel.DESTRUCTIVE and not cats:
                s.audit.record(event="preapproved", tool=call.name, args=arguments, level=int(decision.level))
            elif not ctx.interactive:
                s.audit.record(event="denied", tool=call.name, args=arguments, level=int(decision.level), reason="needs approval; no user present")
                return ToolResult.failure("This action needs the user's approval and none can be requested here.")
            else:
                try:
                    preview = tool.preview(args, s)[:6000]
                except Exception:
                    preview = ""
                request = ApprovalRequest(
                    tool=call.name, summary=summary, level=int(decision.level),
                    reason=(f"{_cats.describe(cats).capitalize()}: {decision.reason}" if cats else decision.reason),
                    arguments=arguments, model_reason=model_reason, preview=preview,
                )
                previous_state = s.state.state
                await s.state.set_state(AssistantState.AWAITING_APPROVAL, summary)
                if s.tasks and ctx.task_id:
                    await s.tasks.set_state(ctx.task_id, "awaiting_approval")
                try:
                    approved = await s.approvals.request(request)
                except asyncio.CancelledError:
                    s.audit.record(event="approval", tool=call.name, args=arguments, level=int(decision.level), approved=False, reason="request cancelled while waiting")
                    raise
                if s.tasks and ctx.task_id:
                    await s.tasks.set_state(ctx.task_id, "running")
                await s.state.set_state(previous_state)
                s.audit.record(event="approval", tool=call.name, args=arguments, level=int(decision.level), approved=approved)
                if not approved:
                    return ToolResult.failure("The user declined this action. Do not retry it.")

        await bus.publish(Event(EventType.TOOL_STARTED, {**base, "summary": summary}))
        started = time.perf_counter()
        try:
            result = await asyncio.wait_for(tool.run(args, ctx), tool.timeout)
        except TimeoutError:
            result = ToolResult.failure(f"{call.name} timed out after {tool.timeout:.0f}s")
        except asyncio.CancelledError:
            s.audit.record(event="cancelled", tool=call.name, args=arguments)
            await bus.publish(Event(EventType.TOOL_FAILED, {**base, "error": "cancelled"}))
            raise
        except PermissionDenied as exc:
            result = ToolResult.failure(f"Denied: {exc}")
        except Exception as exc:
            log.exception("Tool %s crashed", call.name)
            result = ToolResult.failure(f"{call.name} failed: {exc}")
        elapsed = round((time.perf_counter() - started) * 1000)

        payload: dict[str, Any] = {**base, "summary": summary, "ms": elapsed, "result": result.summary[:300]}
        await bus.publish(Event(EventType.TOOL_COMPLETED if result.ok else EventType.TOOL_FAILED, payload))
        if decision.level >= RiskLevel.REVERSIBLE or not result.ok:
            s.audit.record(event="executed", tool=call.name, args=arguments, level=int(decision.level), ok=result.ok, ms=elapsed, result=result.summary[:500])
        return result
