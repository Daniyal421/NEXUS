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
from nexus.companion.tsundere import CuteTamer, Tsundere
from nexus.companion import vibe as _vibe
from nexus.companion.vibe import Vibe
from nexus.core.conversation import Conversation
from nexus.core.events import Event, EventType, current_trace, new_trace_id
from nexus.core.state import AssistantState
from nexus.core.tasks import TaskState
from nexus.core.tool_selector import CORE as CORE_TOOLS, ToolSelector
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
    r"\b(?:script|file|app|program|code|folder|project)(?:'s| is| has been)? (?:made|ready|written|created|done|set up|finished)\b|"
    r"^done[.!]|it(?:'s| is) (?:now )?(?:open|closed|running|created|deleted)|"
    r"\bi(?:'ve| have)? (?:stopped|paused|halted|silenced|resumed|skipped)\b|"
    r"\b(?:playback|music|song|track|playlist|loop|soundtrack|audio|it)(?:'s| is| has been| was)? (?:now )?(?:stopped|paused|halted|silenced|silent|resumed)\b)",
    re.IGNORECASE,
)

_NEEDS_TOOL = (
    "SYSTEM CHECK: this request needs real information from or an action on the computer, "
    "and you answered without using a tool. Call the appropriate tool now. Do not answer from memory or guess."
)
LIVE_DATA_CATEGORIES = {"system", "desktop", "filesystem", "vision", "development", "automation", "terminal", "browser",
                        "productivity"}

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


_DEEP = re.compile(r"^(?:(?:hey|ok|okay)\s+nexus[,\s]+)?(?:please\s+)?(?:think\s+(?:really\s+)?(?:hard|carefully|deeply|it through|step by step)"
                   r"|deep(?:ly)?[\s-]?think(?:ing)?|take your time)(?:\s+(?:about|on))?[,:]?\s+(?=\S)", re.I)


def split_deep_think(text: str) -> tuple[str, bool]:
    """ "think hard about X" → ("X", True): that one request gets reasoning mode."""
    m = _DEEP.match(text)
    return (text[m.end():].strip(), True) if m else (text, False)


def _known_names(s) -> set[str]:
    """Installed apps and learned names, so "Prisb" can become Prism."""
    names: set[str] = set()
    try:
        from nexus.companion.resolve import vocabulary

        names.update(w for v in vocabulary(s) for w in v.split())
    except Exception:
        pass
    if s.apps is not None:
        try:
            names.update(w for a in s.apps.all() for w in a.name.split() if len(w) >= 3)
        except Exception:
            pass
    return names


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
        self._last_exchange: tuple[str, str] | None = None  # for learning from "no, I meant…"
        self._offered: set[str] = set()  # commitments already offered a reminder for
        self._tsundere = Tsundere()  # cute mode: a different flustered reaction each compliment
        self._vibe = Vibe()  # lively normal mode: a fresh way to react each turn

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
            text, self._deep = split_deep_think(text)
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

    async def _library_passages(self, text: str, modality: str) -> list:
        lib = self.s.extras.get("library")
        n = self.s.config.memory.library_passages
        self.s.extras["library_in_request"] = []
        if lib is None or n <= 0 or modality == "automation" or len(text) < 8:
            return []
        try:
            hits = await lib.retrieve(text, limit=n)
        except Exception as exc:  # the library must never break a turn
            log.warning("Library retrieval failed: %s", exc)
            return []
        if hits:
            used = list(dict.fromkeys(h.cite() for h in hits))
            self.s.extras["library_in_request"] = list(dict.fromkeys(h.title for h in hits))
            await self.s.bus.publish(Event("library.used", {"items": used, "ids": sorted({h.item_id for h in hits})}, source="library"))
        return hits

    async def _environment(self) -> dict[str, str]:
        env: dict[str, str] = {"Home directory": str(__import__("pathlib").Path.home())}
        h = self.s.desktop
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

        # "switch to normal mode" / "cute mode": personality + voice preset, no model needed
        from nexus.companion import modes as _modes

        wanted = _modes.parse(text) if modality != "automation" else None
        if wanted == "cute" and not s.config.modes.cute_enabled:
            reply = "Cute mode is switched off in my settings (modes.cute_enabled in config.toml)."
            await s.store.call(self.conversation.record_turn, text, reply, [])
            return TurnResult(reply, task_id, ok=True)
        if wanted and self.registry.get("set_assistant_mode"):
            ctx = ToolContext(services=s, cancel=self._cancel, trace_id=current_trace.get() or "", task_id=task_id)
            res = await self.executor.execute(ToolCall("set_assistant_mode", {"mode": wanted}), ctx)
            reply = _modes.CONFIRM[wanted] if res.ok else f"I couldn't switch modes: {res.error or res.summary}"
            await s.store.call(self.conversation.record_turn, text, reply, [])
            return TurnResult(reply, task_id, ok=res.ok, tools=[{"tool": "set_assistant_mode", "ok": res.ok, "summary": res.summary}])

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

        # Obvious single-step requests (timers, to-dos, maths, units, mic, credits) skip tool choosing.
        from nexus.core import fast_intents as _fast

        _fast._APPS = s.apps
        blocked = voice and s.config.voice.blocked_nose
        if blocked:  # "lock by cobputer" → "lock by computer" (only non-words change here)
            from nexus.voice import nasal

            fixed = nasal.repair(text, _known_names(s))
            if fixed != text:
                log.info("Heard %r as %r (blocked nose)", text, fixed)
                text = fixed
        intent = _fast.parse(text) if modality != "automation" else None
        if intent is None and blocked:  # commands get a second try: "by" → "my", "dot" → "not"
            swapped = nasal.command_swap(text)
            if swapped != text and (intent := _fast.parse(swapped)):
                log.info("Heard %r as %r (blocked nose, command)", text, swapped)
                text = swapped
        if intent and intent.tool in {t.name for t in self.registry.available(s, set(s.config.tools.disabled))}:
            return await self._fast_turn(text, intent, modality, task_id)

        # Spoken requests: fix misheard names first ("who made under tail" → Undertale), locally.
        if voice and s.config.voice.fix_mishearings:
            from nexus.companion.resolve import tidy

            text = await tidy(s, text, blocked_nose=s.config.voice.blocked_nose)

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
            name=s.config.general.assistant_name, also=s.config.general.also_called,
            tools_available=bool(tools),
            voice=voice,
        )
        context = build_context_note(memories=memories, environment=await self._environment())
        if _WANTS_CLAUDE.search(text) and any(t.name == "code_with_claude" for t in selected):
            # An explicit "use Claude" is an instruction, not a hint: offer only that tool so the
            # small model can't wander off investigating the project itself.
            tools = [t.schema() for t in selected if t.name == "code_with_claude"]
            context += ("\nThe user asked for Claude Code: call code_with_claude now with their full request "
                        "and the project folder.")
        elif _WANTS_VOICE_ROUTINE.search(text) and any(t.name == "create_voice_routine" for t in available):
            planner = next(t for t in available if t.name == "create_voice_routine")
            tools = [planner.schema()]
            context += ("\nThe user wants a spoken-phrase routine: call create_voice_routine now with the phrase and "
                        "one plain-English step per action, in order.")
        history = self.conversation.history()
        context += _habit_note(s.config.general.personality, history)
        if s.config.general.personality == "femboy":
            context += self._tsundere.note(text, history)
        elif s.config.general.personality == "lively" and modality != "automation":
            context += self._vibe.note(text, history)
        elif s.config.general.personality == "sophisticated" and modality != "automation":
            context += _vibe.butler_note(text, history)
        library_hits = await self._library_passages(text, modality)
        request = ChatMessage("user", text)
        if library_hits:  # right next to the question, where small models actually use it (history keeps just the text)
            from nexus.memory.library import context_block

            request = ChatMessage("user", f"{context_block(library_hits)}\n\nMy question: {text}")
        messages = [
            ChatMessage("system", system),
            *history,
            *self.conversation.working_context(),
            ChatMessage("system", context),
            request,
        ]
        budget = s.config.ai.context_window - min(s.config.ai.max_output_tokens, 768) - 256
        keep_tools = {t.name for t in selected if t.name in CORE_TOOLS}
        tool_messages: list[ChatMessage] = []
        executed: list[dict[str, Any]] = []
        failed_calls: dict[str, str] = {}      # tool+arguments that failed this turn → the error
        ctx = ToolContext(services=s, cancel=self._cancel, trace_id=current_trace.get() or "", task_id=task_id)
        if library_hits:
            ctx.tainted = True  # passages from files are data; sending anything out afterwards asks first
        corrected = False
        nudged = False
        failure_checked = False
        from nexus.ui.selection import is_selection_request

        needs_live_data = bool(self.selector.categories_for(text, include_recent=False) & LIVE_DATA_CATEGORIES) and not text.rstrip().endswith("?!")
        if needs_live_data and _vibe.moment(text) in ("win", "down", "praise", "greeting") and "?" not in text:
            needs_live_data = False  # "I finally got my hyprlock looking good" is news, not a request
        if library_hits:
            needs_live_data = False  # the user's own notes are the answer; don't push it to go and "verify"
        if is_selection_request(text):  # SUPER+X: the highlighted text is the whole input
            needs_live_data, tools = False, []
        reply = ""

        sentence_limit = s.config.voice.max_spoken_sentences if voice and not _WANTS_DETAIL.search(text) else 0
        if task_id and s.tasks:
            await s.tasks.set_state(task_id, TaskState.RUNNING)

        for step in range(s.config.tools.max_steps + 1):
            await s.state.set_state(AssistantState.THINKING)
            allow_tools = tools if step < s.config.tools.max_steps else None
            used = {e["tool"] for e in executed}
            fitted, fitted_tools = fit_turn(messages, allow_tools, request=request, budget=budget, keep_tools=keep_tools | used)
            try:
                reply, calls = await self._generate(models.active, fitted, fitted_tools, sentence_limit)
            except ProviderError as exc:
                if not _is_context_overflow(exc):
                    raise
                # Our estimate was off for this prompt: retry once with a much smaller one.
                log.warning("Context overflow despite trimming (%s); retrying smaller", exc)
                fitted, fitted_tools = fit_turn(messages, allow_tools, request=request, budget=int(budget * 0.6),
                                                keep_tools=keep_tools | used)
                reply, calls = await self._generate(models.active, fitted, fitted_tools, sentence_limit)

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
                key = _call_key(call.name, call.arguments)
                if key in failed_calls:
                    # the same call already failed this turn: running it again can only fail again
                    from nexus.tools.base import ToolResult

                    result = ToolResult.failure(
                        f"You already ran exactly this and it failed: {failed_calls[key]} Don't repeat it: "
                        "change the arguments, try a different approach, or tell the user what went wrong.")
                else:
                    result = await self.executor.execute(call, ctx, model_reason=reply[:200])
                    if not result.ok and not _TRANSIENT.search(result.summary or ""):
                        failed_calls[key] = (result.summary or "")[:200]
                tool = self.registry.get(call.name)
                summary = tool.describe(tool.Args.model_validate(call.arguments)) if tool and result.ok else call.name
                executed.append({"tool": call.name, "ok": result.ok, "summary": result.summary[:200]})
                if task_id and s.tasks:
                    await s.tasks.add_step(task_id, call.name, summary, result.ok, result.summary)
                content = result.for_model()
                from nexus.security import untrusted

                if tool and untrusted.is_untrusted(call.name, tool.category):
                    content = untrusted.wrap(call.name, content)
                    ctx.tainted = True
                msg = ChatMessage("tool", content, tool_name=call.name, tool_call_id=call.id)
                messages.append(msg)
                tool_messages += [ChatMessage("assistant", "", tool_calls=[call]), msg]
        else:
            reply = reply or "I ran out of steps before finishing. Here's where it stands: " + "; ".join(e["summary"] for e in executed[-3:])

        self.selector.record([e["tool"] for e in executed], available)
        reply = _clean(reply) or ("Done." if executed and all(e["ok"] for e in executed) else "I don't have an answer for that.")
        if s.config.proactive.offer_commitment_reminders and not any(
                e["tool"] in ("set_reminder", "add_todo", "set_timer") for e in executed):
            from nexus.companion import commitments

            found = commitments.detect(text)
            if found and found["what"] not in self._offered:
                self._offered.add(found["what"])
                ask = commitments.offer(found)
                reply = f"{reply} {ask}"
                await s.bus.publish(Event(EventType.RESPONSE_CHUNK, {"text": " " + ask}))
        await s.store.call(self.conversation.record_turn, text, reply, tool_messages)

        if s.memory and s.config.memory.auto_create:
            job = asyncio.create_task(self._extract(text, reply, self._last_exchange))
            self._background.add(job)
            job.add_done_callback(self._background.discard)
        self._last_exchange = (text, reply)

        ok = not executed or any(e["ok"] for e in executed)
        return TurnResult(reply, task_id, ok=ok, tools=executed)

    async def _fast_turn(self, text: str, intent, modality: str, task_id: str | None) -> TurnResult:
        from nexus.core import fast_intents as _fast

        s = self.s
        voice = modality == "voice"
        if task_id and s.tasks:
            await s.tasks.set_state(task_id, TaskState.RUNNING)
        await s.state.set_state(AssistantState.EXECUTING)
        ctx = ToolContext(services=s, cancel=self._cancel, trace_id=current_trace.get() or "", task_id=task_id)
        res = await self.executor.execute(ToolCall(intent.tool, intent.args), ctx)
        log.info("Fast path: %s %s -> %s", intent.tool, intent.args, "ok" if res.ok else "failed")
        result = res.summary if res.ok else f"FAILED: {res.error or res.summary}"
        reply = ""
        if s.models is not None:
            try:
                await s.state.set_state(AssistantState.THINKING)
                system = build_system_prompt(personality=s.config.general.personality, extra=s.config.ai.system_prompt_extra,
            name=s.config.general.assistant_name, also=s.config.general.also_called,
                                             tools_available=False, voice=voice)
                msgs = [ChatMessage("system", system), ChatMessage("user", text),
                        ChatMessage("system", _fast.PHRASE.format(result=result[:1500]))]
                limit = s.config.voice.max_spoken_sentences if voice else 0
                reply, _ = await self._generate(s.models.active, msgs, None, limit)
                reply = _clean(reply)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("Couldn't phrase the fast-path result: %s", exc)
        if not reply.strip():
            reply = res.summary if res.ok else f"That didn't work: {res.error or res.summary}"
        await s.store.call(self.conversation.record_turn, text, reply, [])
        return TurnResult(reply, task_id, ok=res.ok, tools=[{"tool": intent.tool, "ok": res.ok, "summary": res.summary}])

    async def _generate(self, model: str, messages: list[ChatMessage], tools: list[dict] | None,
                        sentence_limit: int = 0) -> tuple[str, list[ToolCall]]:
        """Stream one model call. With sentence_limit (spoken replies), stop generating
        once that many sentences are out: nobody wants a speaker to monologue."""
        s = self.s
        assert s.models
        reply = ""
        calls: list[ToolCall] = []
        # Outside cute mode, pet names and cute tics are removed before anyone sees or hears
        # them (text is held back to the next punctuation so words aren't split).
        scrub = s.config.general.personality != "femboy"
        # In cute mode the tics are kept but rationed (one stammer, one *action*, …).
        said = [m.content for m in self.conversation.history() if m.role == "assistant" and m.content][-2:]
        tamer = None if scrub else CuteTamer(*reversed(said))
        tidy = (lambda t, start: scrub_cute(t, start=start)) if scrub else (lambda t, start: tamer.filter(t, start=start))
        held = ""
        capped = False
        options = s.models.options()
        if getattr(self, "_deep", False):  # "think hard about …": reasoning on, room to write, the heavy model if set
            model = s.config.ai.heavy_model or model
            options = s.models.options(think=True, max_output_tokens=max(options.max_output_tokens, 4096))
            sentence_limit = 0
        stream = s.models.provider.stream_chat(model, messages, tools=tools, options=options)
        try:
            async for chunk in stream:
                if self._cancel.is_set():
                    raise asyncio.CancelledError
                piece = chunk.text
                if piece and not (reply + held + piece).lstrip().startswith(("{", "[", "<", "`")):
                    held += piece
                    m = None
                    for m in _BREAK.finditer(held):
                        pass
                    if m is None:
                        piece = ""
                    else:
                        piece, held = tidy(held[:m.end()], not reply), held[m.end():]
                if piece:
                    cut = _sentence_cut(reply + piece, sentence_limit) if sentence_limit and not reply.lstrip().startswith(("{", "[", "<")) else None
                    if cut is not None:
                        piece = (reply + piece)[:cut][len(reply):]
                    reply += piece
                    if piece:
                        await s.bus.publish(Event(EventType.RESPONSE_CHUNK, {"text": piece}))
                    if cut is not None:
                        log.debug("Spoken reply capped at %d sentences", sentence_limit)
                        capped = True
                        break
                calls.extend(chunk.tool_calls)
                if chunk.done and chunk.stats:
                    await s.bus.publish(Event("ai.stats", {"model": model, **chunk.stats}))
        finally:
            closer = getattr(stream, "aclose", None)
            if closer:
                await closer()
        if held and not capped:
            tail = tidy(held, not reply)
            if tail:
                reply += tail
                await s.bus.publish(Event(EventType.RESPONSE_CHUNK, {"text": tail}))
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
            name=s.config.general.assistant_name, also=s.config.general.also_called,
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

    async def _extract(self, user_text: str, reply: str, previous: tuple[str, str] | None = None) -> None:
        from nexus.memory.manager import is_correction

        if previous and is_correction(user_text):
            try:
                lesson = await self.s.memory.learn_from_correction(previous[0], previous[1], user_text)  # type: ignore[union-attr]
                if lesson:
                    log.info("Learned from a correction: %s", lesson.content)
            except Exception:
                log.exception("Learning from a correction failed")
        try:
            created = await self.s.memory.extract_from_turn(user_text, reply)  # type: ignore[union-attr]
            if created:
                log.info("Auto-saved %d memories", len(created))
        except Exception:
            log.exception("Memory extraction failed")

    async def drain(self) -> None:
        if self._background:
            await asyncio.wait(self._background, timeout=10)


_TRANSIENT = re.compile(r"time(?:d)? ?out|did not answer|try again|temporar|unavailable|connection", re.I)


def _call_key(name: str, arguments: Any) -> str:
    import json

    try:
        return name + json.dumps(arguments, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return name + repr(arguments)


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


# "when I say goodnight, …": a spoken-phrase routine (the small model won't pick the planner on its own)
_WANTS_VOICE_ROUTINE = re.compile(r"\b(?:when|whenever|every ?time|if) i (?:say|tell you)\b", re.I)
_WANTS_CLAUDE = re.compile(r"\b(use|with|ask|get|have|let) claude\b|\bclaude code\b|\bclaude (do|fix|build|write|handle)", re.I)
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
    # Measured on qwen3 with real prompts: ~3.5 chars/token for prose, ~3.6 for tool JSON.
    # 3.2 keeps a safety margin.
    return int(len(text) / 3.2) + 4


def _message_tokens(m: ChatMessage) -> int:
    import json as _json

    n = _estimate_tokens(m.content)
    for call in m.tool_calls or []:
        n += _estimate_tokens(call.name + _json.dumps(call.arguments, default=str))
    return n


def _tools_tokens(tools: list[dict] | None) -> int:
    import json as _json

    return _estimate_tokens(_json.dumps(tools)) if tools else 0


def _shorten(m: ChatMessage, chars: int) -> ChatMessage:
    if len(m.content) <= chars:
        return m
    return ChatMessage(m.role, m.content[:chars] + f"… [shortened, {len(m.content) - chars} chars cut to fit]",
                       tool_calls=m.tool_calls, tool_name=m.tool_name)


def fit_turn(messages: list[ChatMessage], tools: list[dict] | None, *, request: ChatMessage, budget: int,
             keep_tools: set[str] = frozenset()) -> tuple[list[ChatMessage], list[dict] | None]:
    """Make one model call fit the context window. Ollama would otherwise reject it
    (or silently cut the persona and safety rules off the front).

    Layout: [system, *history, context note, request, *this turn's tool work].
    Shrinks in order of least harm: oldest history → earlier tool results of this
    turn → tools nobody asked for → the latest tool result.
    """
    msgs = list(messages)
    tools = list(tools) if tools else tools

    def size() -> int:
        return sum(_message_tokens(m) for m in msgs) + _tools_tokens(tools)

    if size() <= budget:
        return msgs, tools
    anchor = next(i for i, m in enumerate(msgs) if m is request)
    # 1. oldest history (index 1 .. before the context note)
    while size() > budget and anchor > 2:
        msgs.pop(1)
        anchor -= 1
        while anchor > 2 and msgs[1].role == "tool":  # never start on an orphaned tool result
            msgs.pop(1)
            anchor -= 1
    # 2. earlier tool results of this turn
    tool_idx = [i for i in range(anchor + 1, len(msgs)) if msgs[i].role == "tool"]
    for i in tool_idx[:-1]:
        if size() <= budget:
            break
        msgs[i] = _shorten(msgs[i], 600)
    # 3. tools: drop the biggest optional schemas first
    if tools and size() > budget:
        import json as _json

        optional = sorted((t for t in tools if t["function"]["name"] not in keep_tools), key=lambda t: -len(_json.dumps(t)))
        for t in optional:
            if size() <= budget:
                break
            tools.remove(t)
    # 4. the latest tool result
    if tool_idx and size() > budget:
        over = size() - budget
        last = msgs[tool_idx[-1]]
        msgs[tool_idx[-1]] = _shorten(last, max(300, len(last.content) - int(over * 3.2) - 200))
    if size() > budget:
        log.warning("Prompt still ~%d tokens over budget after trimming", size() - budget)
    return msgs, tools


def fit_to_context(*, system: ChatMessage, history: list[ChatMessage], tail: list[ChatMessage],
                   tools: list[dict] | None, context_window: int, reserve: int) -> list[ChatMessage]:
    """Drop the oldest history until the prompt fits (tools untouched)."""
    budget = context_window - reserve - 256
    msgs, _ = fit_turn([system, *history, *tail], None, request=tail[-1], budget=budget - _tools_tokens(tools))
    return msgs


def _is_context_overflow(exc: Exception) -> bool:
    return "exceeds the available context" in str(exc) or "context size" in str(exc)


_NYA = re.compile(r"\bnya+\b", re.I)
_BREAK = re.compile(r"[.!?\u2026]+[)\]\"'\u201d\u2019]*\s+|\n")  # whole sentences

_PETS = (r"pookie(?:[\s-]*bears?)?|cutie(?:[\s-]*pie)?|sweetie(?:[\s-]*pie)?|sweetheart|babe|baby\s*girl|baby|bae|bestie|"
         r"hun|hon|honey(?:[\s-]*bunny)?|darling|dearie|dear|love|princess|pumpkin|sugar|kitten|cupcake|buttercup|"
         r"snookums|boo|angel|cutiepie|lovebug|sunshine")
_ALWAYS_PET = re.compile(r",?\s*\b(?:my\s+)?(?:pookie(?:[\s-]*bears?)?|cutie(?:[\s-]*pie)?|sweetie(?:[\s-]*pie)?|bestie|bae|"
                         r"snookums|lovebug|cupcake|honey[\s-]*bunny|sweetheart|darling|dearie)\b", re.I)
_ADDRESS = re.compile(rf"(,\s*|^\s*|(?<=[.!?])\s+|\b(?:hey|hi|hello|alright|okay|ok|sure|yes|yeah|yep|night|morning|thanks|aww)\s+)"
                      rf"(?:my\s+)?(?:{_PETS})(?=\s*(?:[,.!?;:\u2014\u2026~]|$))", re.I)
_TICS = re.compile(r"\b(?:nya+|mew+|(?:e?he){2,}h?|tee+[\s-]?hee+|uwu|owo|kya+|ufufu+|fufu+)\b(?:~+|[.!,](?!\S))?\s*|~+(?![/\w])|(?<![\w*])\*[a-z][a-z ]{1,38}\*(?![\w*])\s*", re.I)
_STAMMER = re.compile(r"\b([A-Za-z])-(?=\1)", re.I)


def scrub_cute(text: str, *, start: bool = False) -> str:
    """Remove pet names ("pookie bear", "babe"…) and cute-mode tics ("nya", "hehe", "~",
    "*blushes*", "s-stop") from a reply in a non-cute personality."""
    if not (_ALWAYS_PET.search(text) or _ADDRESS.search(text) or _TICS.search(text) or _STAMMER.search(text)):
        return text
    lead = text[: len(text) - len(text.lstrip())]
    out = re.sub(r"~+(?=\s+[A-Z])", ".", text)
    out = _ALWAYS_PET.sub("", out)
    out = _ADDRESS.sub(lambda m: m.group(1) if m.group(1).strip(" ,") else ("" if "," in m.group(1) else m.group(1)), out)
    out = _TICS.sub("", out)
    out = _STAMMER.sub("", out)
    out = re.sub(r"\s+([,.!?;:])", r"\1", out)
    out = re.sub(r"([,;:])(?=\s*[.!?])", "", out)
    out = re.sub(r"^\s*[,.;:\u2026]+\s*", "", out)
    out = re.sub(r"([.!?]\s+)[,.;:\u2026]+\s*", r"\1", out)
    out = re.sub(r"[ \t]{2,}", " ", out)
    if start:
        out = out.lstrip()
        out = out[:1].upper() + out[1:]
    out = re.sub(r"([.!?]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), out)
    if text and not text[-1].isspace():  # the end of the reply: don't leave "connected,"
        out = re.sub(r"[\s,;:]+$", ".", out) if re.search(r"[,;:]\s*$", out) else out.rstrip()
    if not re.search(r"\w", out):
        return ""
    if not start:
        out = out[:1].upper() + out[1:]
    return (lead if not start else "") + out if out.strip() else ("" if start else (" " if text.endswith(" ") else ""))


def _habit_note(personality: str, history: list[ChatMessage]) -> str:
    """Small models latch onto a catchphrase and say it every time; the persona wants
    the femboy's "nya" now and then, so after one it's off-limits for the next reply."""
    if personality != "femboy":
        return ""
    last = next((m.content for m in reversed(history) if m.role == "assistant" and m.content), "")
    return "\nYou said \"nya\" last time, so don't say it in this reply." if _NYA.search(last) else ""


def _clean(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    text = re.sub("[\U0001F1E6-\U0001F1FF\U0001F300-\U0001FAFF\u2600-\u27BF]\uFE0F?", "", text)  # the persona has no emoji (flags too)
    return re.sub(r"[ \t]+([.,!?])", r"\1", text).strip()
