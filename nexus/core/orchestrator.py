"""NEXUS Core: owns the request lifecycle.

receive → (transcribe) → task → retrieve memories → build prompt → model ⇄ tools
(validated, policy-checked, approved, executed, verified) → reply (streamed to
UI/TTS) → persist turn → extract memories.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any

from nexus.ai.prompts import build_context_note, build_system_prompt
from nexus.ai.provider import ChatMessage, ModelUnavailableError, ProviderError, ToolCall
from nexus.app.services import Services
from nexus.core.conversation import Conversation
from nexus.core.events import Event, EventType, current_trace, new_trace_id
from nexus.core.state import AssistantState
from nexus.core.tasks import TaskState
from nexus.core.tool_selector import ToolSelector
from nexus.tools.base import ToolContext, ToolResult
from nexus.tools.executor import ToolExecutor
from nexus.tools.registry import ToolRegistry

log = logging.getLogger("nexus.core")

# Phrases claiming a completed action. If the model says this but no tool ran
# successfully this turn, it gets one chance to act or correct itself.
_ACTION_CLAIM = re.compile(
    r"\b(i(?:'ve| have)? (?:opened|launched|started|closed|created|deleted|moved|saved|switched|focused|edited|installed|ran|run|set|muted|turned|remembered|noted|listed)|"
    r"\b(?:open|close|list|launch|remember|search|focus|switch)\w* (?:requested|declared|initiated|completed|executed)\b|"
    r"\b(?:has|have) been (?:opened|closed|launched|created|deleted|moved|saved|remembered|checked|found|listed|updated|set)\b|"
    r"(?:opening|launching|closing|switching to)\b.*\bnow|"
    r"\bi(?:'ve| have)? (?:got|put|lined) (?:\w+ ){0,5}(?:queued|playing|lined up|on)\b|"
    r"\b(?:queued|lined) up\b|\b(?:now playing|is playing|are playing)\b|"
    r"^done[.!]|it(?:'s| is) (?:now )?(?:open|closed|running|created|deleted))",
    re.IGNORECASE,
)

_NEEDS_TOOL = (
    "SYSTEM CHECK: this request needs real information from or an action on the computer, "
    "and you answered without using a tool. Call the appropriate tool now. Do not answer from memory or guess."
)
LIVE_DATA_CATEGORIES = {"system", "desktop", "filesystem", "vision", "development", "automation", "terminal", "browser"}

_ACKNOWLEDGES_FAILURE = re.compile(
    r"\b(not|n't|couldn't|could not|failed|fail|unable|error|didn't|wasn't|isn't|but|however|sign in|log in|"
    r"declined|denied|blocked|refused|problem|issue|unfortunately)\b",
    re.IGNORECASE,
)

_FAILURE_CHECK = (
    "SYSTEM CHECK: some actions in this turn failed: {failures}. Your reply does not say so. "
    "Rewrite your reply so the user knows exactly what worked and what did not."
)

_CORRECTION = (
    "SYSTEM CHECK: your last reply describes an action as done, but no tool was executed "
    "successfully in this turn. Either call the appropriate tool now, or tell the user plainly "
    "that you have not done it."
)


@dataclass(slots=True)
class TurnResult:
    text: str
    task_id: str | None
    ok: bool = True
    tools: list[dict[str, Any]] = field(default_factory=list)
    cancelled: bool = False
    elapsed_ms: int = 0


class Orchestrator:
    def __init__(self, services: Services, registry: ToolRegistry) -> None:
        self.s = services
        self.registry = registry
        self.executor = ToolExecutor(registry, services)
        self.conversation = Conversation(services.store, services.config.memory.history_messages)
        self.selector = ToolSelector()
        self._turn: asyncio.Task[TurnResult] | None = None
        self._cancel = asyncio.Event()
        self._lock = asyncio.Lock()
        self._background: set[asyncio.Task[Any]] = set()

    # ── public API ───────────────────────────────────────────────────────
    @property
    def busy(self) -> bool:
        return self._turn is not None and not self._turn.done()

    async def submit(self, text: str, *, modality: str = "text") -> TurnResult:
        """Handle a request; a new request pre-empts one still running."""
        if self.busy:
            await self.cancel("superseded by a new request")
        for job in list(self._background):  # background extraction must not hold up a live turn
            job.cancel()
        async with self._lock:
            self._cancel = asyncio.Event()
            self._turn = asyncio.create_task(self._handle(text, modality))
            try:
                return await self._turn
            except asyncio.CancelledError:
                if asyncio.current_task() and asyncio.current_task().cancelling():  # type: ignore[union-attr]
                    raise
                return TurnResult("Stopped.", None, ok=False, cancelled=True)

    async def cancel(self, reason: str = "cancelled by user") -> bool:
        """Cancel the running turn. Completed tool work is kept; the task records what finished."""
        if not self.busy:
            return False
        self._cancel.set()
        self.s.approvals.deny_all()
        assert self._turn
        self._turn.cancel(reason)
        try:
            await self._turn
        except (asyncio.CancelledError, Exception):
            pass
        return True

    def new_conversation(self) -> int:
        return self.conversation.new()

    # ── lifecycle ────────────────────────────────────────────────────────
    async def _handle(self, text: str, modality: str) -> TurnResult:
        s = self.s
        token = current_trace.set(new_trace_id())
        started = time.perf_counter()
        task = None
        try:
            text = text.strip()
            await s.bus.publish(Event(EventType.USER_REQUEST, {"text": text, "modality": modality}))
            await s.state.set_state(AssistantState.PROCESSING)
            if s.tasks:
                task = await s.tasks.create(text, trace_id=current_trace.get(), conversation_id=self.conversation.conversation_id)
                await s.tasks.set_state(task.id, TaskState.PLANNING)

            result = await self._run_agent(text, modality, task.id if task else None)
            result.elapsed_ms = round((time.perf_counter() - started) * 1000)

            if task:
                await s.tasks.set_state(task.id, TaskState.COMPLETED if result.ok else TaskState.FAILED,
                                        result=result.text, error=None if result.ok else result.text)
            await s.bus.publish(Event(EventType.RESPONSE_GENERATED, {"text": result.text, "ok": result.ok, "task_id": result.task_id, "ms": result.elapsed_ms, "modality": modality}))
            await s.state.set_state(AssistantState.IDLE)
            return result

        except asyncio.CancelledError:
            if task:
                try:
                    await s.tasks.set_state(task.id, TaskState.CANCELLED, error="cancelled")
                except Exception:
                    pass
            await s.bus.publish(Event(EventType.RESPONSE_GENERATED, {"text": "", "cancelled": True}))
            await s.state.set_state(AssistantState.IDLE)
            raise
        except (ModelUnavailableError, ProviderError) as exc:
            log.warning("Inference failed: %s", exc)
            message = (
                f"My language model isn't available right now ({exc}). "
                "Check that Ollama is running, or pick another model in settings."
            )
            if task:
                await s.tasks.set_state(task.id, TaskState.FAILED, error=str(exc))
            await s.state.set_state(AssistantState.ERROR, "language model unavailable")
            await s.bus.publish(Event(EventType.RESPONSE_GENERATED, {"text": message, "ok": False}))
            return TurnResult(message, task.id if task else None, ok=False)
        except Exception as exc:
            log.exception("Turn failed")
            if task:
                await s.tasks.set_state(task.id, TaskState.FAILED, error=repr(exc))
            await s.state.set_state(AssistantState.ERROR, "internal error")
            message = "Something broke while handling that. The details are in the log."
            await s.bus.publish(Event(EventType.RESPONSE_GENERATED, {"text": message, "ok": False}))
            return TurnResult(message, task.id if task else None, ok=False)
        finally:
            current_trace.reset(token)

    async def _environment(self) -> dict[str, str]:
        env: dict[str, str] = {"Home directory": str(__import__("pathlib").Path.home())}
        h = self.s.hyprland
        if h and h.available:
            try:
                win = await asyncio.wait_for(h.active_window(), 1.0)
                if win:
                    env["Focused window"] = f"{win.title} ({win.app_class})"
            except Exception:
                pass
        b = self.s.browser
        if b is not None and b.connected:  # never launches the browser just for context
            try:
                from nexus.desktop.browser import short_url

                tabs = await asyncio.wait_for(b.tabs(), 2.0)
                active = next((t for t in tabs if t.active), None)
                env["Browser"] = f"Zen, {len(tabs)} tabs" + (f"; current tab: {active.title} ({short_url(active.url)})" if active else "")
            except Exception:
                pass
        return env

    async def _run_agent(self, text: str, modality: str, task_id: str | None) -> TurnResult:
        s = self.s
        models = s.models
        assert models is not None
        voice = modality == "voice"

        # User-defined phrase routines ("focus mode") run without the model.
        if s.automation and modality != "automation" and s.config.automation.enabled:
            routine_id = await s.automation.match_phrase(text)
            if routine_id:
                if task_id and s.tasks:
                    await s.tasks.set_state(task_id, TaskState.RUNNING)
                await s.state.set_state(AssistantState.EXECUTING)
                ok, summary = await s.automation.run(routine_id, interactive=True)
                reply = "Done." if ok else f"That routine didn't fully work: {summary[:200]}"
                await s.store.call(self.conversation.record_turn, text, reply, [])
                return TurnResult(reply, task_id, ok=ok, tools=[{"tool": "routine", "ok": ok, "summary": summary[:200]}])

        memories: list[str] = []
        if s.memory:
            try:
                memories = await s.memory.context_for(text)
            except Exception as exc:  # memory failure must not break the turn
                log.warning("Memory retrieval failed: %s", exc)

        disabled = set(s.config.tools.disabled)
        available = self.registry.available(s, disabled)
        selected = self.selector.select(text, available)
        tools = [t.schema() for t in selected]
        log.debug("Offering %d of %d tools", len(tools), len(available))
        system = build_system_prompt(
            personality=s.config.general.personality,
            extra=s.config.ai.system_prompt_extra,
            tools_available=bool(tools),
            voice=voice,
        )
        context = build_context_note(memories=memories, environment=await self._environment())
        messages = fit_to_context(
            system=ChatMessage("system", system),
            history=[*self.conversation.history(), *self.conversation.working_context()],
            tail=[ChatMessage("system", context), ChatMessage("user", text)],
            tools=tools,
            context_window=s.config.ai.context_window,
            reserve=s.config.ai.max_output_tokens,
        )
        tool_messages: list[ChatMessage] = []
        executed: list[dict[str, Any]] = []
        ctx = ToolContext(services=s, cancel=self._cancel, trace_id=current_trace.get() or "", task_id=task_id)
        corrected = False
        nudged = False
        failure_checked = False
        needs_live_data = bool(self.selector.categories_for(text, include_recent=False) & LIVE_DATA_CATEGORIES) and not text.rstrip().endswith("?!")
        reply = ""

        sentence_limit = s.config.voice.max_spoken_sentences if voice and not _WANTS_DETAIL.search(text) else 0
        if task_id and s.tasks:
            await s.tasks.set_state(task_id, TaskState.RUNNING)

        for step in range(s.config.tools.max_steps + 1):
            await s.state.set_state(AssistantState.THINKING)
            allow_tools = tools if step < s.config.tools.max_steps else None
            reply, calls = await self._generate(models.active, messages, allow_tools, sentence_limit)

            if not calls:
                succeeded = any(e["ok"] for e in executed)
                if needs_live_data and not executed and not nudged and tools:
                    nudged = True
                    log.info("Answered without tools on a live-data request; nudging: %r", reply[:120])
                    await s.bus.publish(Event(EventType.RESPONSE_CHUNK, {"retract": True, "reason": "checking with a tool"}))
                    messages += [ChatMessage("assistant", reply), ChatMessage("user", _NEEDS_TOOL)]
                    continue
                if not corrected and not succeeded and tools and _ACTION_CLAIM.search(reply):
                    corrected = True
                    log.info("Unverified action claim; asking the model to act or correct: %r", reply[:120])
                    await s.bus.publish(Event(EventType.RESPONSE_CHUNK, {"retract": True, "reason": "unverified claim withdrawn"}))
                    messages += [ChatMessage("assistant", reply), ChatMessage("user", _CORRECTION)]
                    continue
                if corrected and not succeeded and tools and _ACTION_CLAIM.search(reply) and not re.search(r"\b(not|haven't|didn't|couldn't|can't)\b", reply, re.I):
                    reply += "\n\n(For the record: no action was actually performed.)"
                unresolved = _unresolved_failures(executed)
                if unresolved and not _ACKNOWLEDGES_FAILURE.search(reply):
                    listing = "; ".join(f"{e['tool']}: {e['summary']}" for e in unresolved)
                    if not failure_checked and step < s.config.tools.max_steps:
                        failure_checked = True
                        log.info("Reply hides failed actions; asking for an honest summary: %r", reply[:120])
                        await s.bus.publish(Event(EventType.RESPONSE_CHUNK, {"retract": True, "reason": "a step failed; correcting the summary"}))
                        messages += [ChatMessage("assistant", reply), ChatMessage("user", _FAILURE_CHECK.format(failures=listing))]
                        continue
                    reply += "\n\n(Not everything worked: " + listing + ")"
                break

            messages.append(ChatMessage("assistant", reply, tool_calls=calls))
            await s.state.set_state(AssistantState.EXECUTING)
            for call in calls[:6]:
                if self._cancel.is_set():
                    raise asyncio.CancelledError
                result = await self.executor.execute(call, ctx, model_reason=reply[:200])
                tool = self.registry.get(call.name)
                summary = tool.describe(tool.Args.model_validate(call.arguments)) if tool and result.ok else call.name
                executed.append({"tool": call.name, "ok": result.ok, "summary": result.summary[:200]})
                if task_id and s.tasks:
                    await s.tasks.add_step(task_id, call.name, summary, result.ok, result.summary)
                msg = ChatMessage("tool", result.for_model(), tool_name=call.name)
                messages.append(msg)
                tool_messages += [ChatMessage("assistant", "", tool_calls=[call]), msg]
        else:
            reply = reply or "I ran out of steps before finishing. Here's where it stands: " + "; ".join(e["summary"] for e in executed[-3:])

        self.selector.record([e["tool"] for e in executed], available)
        reply = _clean(reply) or ("Done." if executed and all(e["ok"] for e in executed) else "I don't have an answer for that.")
        await s.store.call(self.conversation.record_turn, text, reply, tool_messages)

        if s.memory and s.config.memory.auto_create:
            job = asyncio.create_task(self._extract(text, reply))
            self._background.add(job)
            job.add_done_callback(self._background.discard)

        ok = not executed or any(e["ok"] for e in executed)
        return TurnResult(reply, task_id, ok=ok, tools=executed)

    async def _generate(self, model: str, messages: list[ChatMessage], tools: list[dict] | None,
                        sentence_limit: int = 0) -> tuple[str, list[ToolCall]]:
        """Stream one model call. With sentence_limit (spoken replies), stop generating
        once that many sentences are out: nobody wants a speaker to monologue."""
        s = self.s
        assert s.models
        reply = ""
        calls: list[ToolCall] = []
        stream = s.models.provider.stream_chat(model, messages, tools=tools, options=s.models.options())
        try:
            async for chunk in stream:
                if self._cancel.is_set():
                    raise asyncio.CancelledError
                if chunk.text:
                    piece = chunk.text
                    cut = _sentence_cut(reply + piece, sentence_limit) if sentence_limit and not reply.lstrip().startswith(("{", "[", "<")) else None
                    if cut is not None:
                        piece = (reply + piece)[:cut][len(reply):]
                    reply += piece
                    if piece:
                        await s.bus.publish(Event(EventType.RESPONSE_CHUNK, {"text": piece}))
                    if cut is not None:
                        log.debug("Spoken reply capped at %d sentences", sentence_limit)
                        break
                calls.extend(chunk.tool_calls)
                if chunk.done and chunk.stats:
                    await s.bus.publish(Event("ai.stats", {"model": model, **chunk.stats}))
        finally:
            closer = getattr(stream, "aclose", None)
            if closer:
                await closer()
        if not calls and tools:
            recovered = recover_tool_calls(reply, {t["function"]["name"] for t in tools})
            if recovered:
                log.info("Recovered %d tool call(s) written as text", len(recovered))
                await s.bus.publish(Event(EventType.RESPONSE_CHUNK, {"retract": True, "reason": "tool call recovered"}))
                return "", recovered
        return reply, calls

    async def warm_up(self) -> None:
        """Load the chat model and pre-read the fixed start of every voice prompt
        (persona + core tools), so the first real request skips both."""
        s = self.s
        if not s.models:
            return
        available = self.registry.available(s, set(s.config.tools.disabled))
        tools = [t.schema() for t in self.selector.select("", available)]
        system = build_system_prompt(personality=s.config.general.personality, extra=s.config.ai.system_prompt_extra,
                                     tools_available=bool(tools), voice=True)
        started = time.perf_counter()
        try:
            async for _ in s.models.provider.stream_chat(
                s.models.active, [ChatMessage("system", system), ChatMessage("user", "hi")],
                tools=tools, options=s.models.options(max_output_tokens=1),
            ):
                pass
            log.info("Model warm (%.1f s)", time.perf_counter() - started)
        except Exception as exc:
            log.info("Warm-up skipped: %s", exc)

    async def _extract(self, user_text: str, reply: str) -> None:
        try:
            created = await self.s.memory.extract_from_turn(user_text, reply)  # type: ignore[union-attr]
            if created:
                log.info("Auto-saved %d memories", len(created))
        except Exception:
            log.exception("Memory extraction failed")

    async def drain(self) -> None:
        if self._background:
            await asyncio.wait(self._background, timeout=10)


def _unresolved_failures(executed: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Failed calls not followed by a successful call of the same tool."""
    out = []
    for i, e in enumerate(executed):
        if not e["ok"] and not any(later["ok"] and later["tool"] == e["tool"] for later in executed[i + 1:]):
            out.append(e)
    return out


_JSON_OBJ = re.compile(r"\{.*\}", re.S)


def recover_tool_calls(text: str, allowed: set[str]) -> list[ToolCall]:
    """Small models sometimes write a tool call as JSON text instead of using the
    native tool-call channel. Recover it — it still goes through validation and
    policy like any other call. Only names of offered tools are accepted."""
    import json

    candidates = re.findall(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", text, re.S)
    if not candidates:
        stripped = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            candidates = [stripped]
    calls = []
    for raw in candidates[:4]:
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            m = _JSON_OBJ.search(raw)
            try:
                obj = json.loads(m.group(0)) if m else None
            except json.JSONDecodeError:
                obj = None
        if not isinstance(obj, dict):
            continue
        name = obj.get("name") or obj.get("tool") or (obj.get("function") or {}).get("name")
        args = obj.get("arguments", obj.get("parameters", (obj.get("function") or {}).get("arguments", {})))
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                args = {}
        if name in allowed and isinstance(args, dict):
            calls.append(ToolCall(str(name), args))
    return calls


_WANTS_DETAIL = re.compile(
    r"\b(explain|in detail|detailed|tell me (about|more)|walk me through|story|list|steps|how do(es)? .* work|read (it|me|out)|summar)",
    re.I,
)
_SENTENCE_END = re.compile(r"[.!?]+[\"'”’)]*(?=\s)")


def _sentence_cut(text: str, limit: int) -> int | None:
    """Index just past the limit-th complete sentence, or None if there aren't that many yet."""
    ends = [m.end() for m in _SENTENCE_END.finditer(text) if not re.search(r"\b(?:Mr|Mrs|Ms|Dr|vs|etc|e\.g|i\.e)\.$", text[: m.end()])]
    return ends[limit - 1] if len(ends) >= limit else None


def _estimate_tokens(text: str) -> int:
    return len(text) // 3 + 4  # conservative for English + JSON (≈3.5-4 chars per token)


def fit_to_context(*, system: ChatMessage, history: list[ChatMessage], tail: list[ChatMessage],
                   tools: list[dict] | None, context_window: int, reserve: int) -> list[ChatMessage]:
    """Drop the oldest history until the prompt fits. Ollama would otherwise cut
    from the *front* — the persona and the safety rules — without saying so."""
    import json as _json

    budget = context_window - reserve - 256
    fixed = _estimate_tokens(system.content) + sum(_estimate_tokens(m.content) for m in tail)
    if tools:
        fixed += _estimate_tokens(_json.dumps(tools))
    kept = list(history)
    while kept and fixed + sum(_estimate_tokens(m.content) + 8 * len(m.tool_calls or []) for m in kept) > budget:
        kept.pop(0)
        while kept and kept[0].role == "tool":  # never start on an orphaned tool result
            kept.pop(0)
    if len(kept) < len(history):
        log.debug("Trimmed %d old messages to fit the context window", len(history) - len(kept))
    return [system, *kept, *tail]


def _clean(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    text = re.sub("[\U0001F300-\U0001FAFF\u2600-\u27BF]\uFE0F?", "", text)  # the persona has no emoji
    return re.sub(r"[ \t]+([.,!?])", r"\1", text).strip()
