"""Qt ⇄ backend bridge.

Lives in the Qt (GUI) thread. Backend events arrive from the asyncio thread
through a queued signal; QML actions are scheduled onto the asyncio loop with
``run_coroutine_threadsafe``. The UI never calls AI, tool or memory code
directly and never blocks on it.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import threading
import logging
import time
from collections import deque
from concurrent.futures import Future
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Property, QObject, Signal, Slot

from nexus.core.config import ConfigError, save_user_settings
from nexus.core.events import Event, EventType
from nexus.ui import settings_schema

if TYPE_CHECKING:
    from nexus.app.runtime import NexusRuntime

log = logging.getLogger("nexus.ui.bridge")


def _jsonable(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


class Bridge(QObject):
    _incoming = Signal(str, "QVariant")

    stateChanged = Signal()
    levelsChanged = Signal()
    conversationChanged = Signal()
    streamingChanged = Signal()
    tasksChanged = Signal()
    healthChanged = Signal()
    approvalChanged = Signal()
    notificationsChanged = Signal()
    memoriesChanged = Signal()
    routinesChanged = Signal()
    settingsChanged = Signal()
    modelsChanged = Signal()
    voiceChanged = Signal()
    diagnosticsChanged = Signal()
    toast = Signal(str, str)  # message, kind (info|error)
    tokenPulse = Signal()
    toolActivity = Signal(str)
    windowCommand = Signal(str)  # show | hide | toggle | expand | compact

    def __init__(self, runtime: "NexusRuntime", loop: asyncio.AbstractEventLoop, graphics_api: str) -> None:
        super().__init__()
        self.rt = runtime
        self.s = runtime.services
        self.loop = loop
        self._graphics = graphics_api
        self._state = "idle"
        self._detail = ""
        self._mic = 0.0
        self._tts = 0.0
        self._speech = False
        self._voice_mode = "off"
        self._conversation: deque[dict[str, Any]] = deque(maxlen=80)
        self._streaming = ""
        self._tasks: list[dict[str, Any]] = []
        self._health: list[dict[str, Any]] = []
        self._approval: dict[str, Any] = {}
        self._notifications: list[dict[str, Any]] = []
        self._unread = 0
        self._memories: list[dict[str, Any]] = []
        self._routines: list[dict[str, Any]] = []
        self._settings: list[dict[str, Any]] = []
        self._models: list[dict[str, Any]] = []
        self._diagnostics: dict[str, Any] = {}
        self._pending_tools: list[str] = []
        self._callbacks: dict[int, tuple[Any, Any]] = {}
        self._callback_lock = threading.Lock()
        self._callback_ids = itertools.count(1)
        self._incoming.connect(self._on_incoming)
        self.s.bus.subscribe("*", self._forward)  # runs in asyncio thread
        self._load_history()

    # ── threading ────────────────────────────────────────────────────────
    def _forward(self, e: Event) -> None:
        if e.type == "voice.level":
            # Levels arrive ~40×/s; coalesce by only forwarding the latest values.
            if e.payload.get("source") == "mic":
                self._mic = float(e.payload.get("level", 0))
                self._speech = bool(e.payload.get("speech", False))
            else:
                self._tts = float(e.payload.get("level", 0))
            self._incoming.emit("levels", None)
            return
        self._incoming.emit(str(e.type), _jsonable(e.payload))

    def _run(self, coro, done=None) -> Future:
        future = asyncio.run_coroutine_threadsafe(coro, self.loop)

        def finished(f: Future) -> None:
            try:
                result = f.result()
            except Exception as exc:
                log.exception("UI action failed")
                self._incoming.emit("ui.error", {"message": str(exc)})
                return
            if done:
                key = next(self._callback_ids)
                with self._callback_lock:  # store before signalling the GUI thread
                    self._callbacks[key] = (done, result)
                self._incoming.emit("ui.callback", {"id": key})

        future.add_done_callback(finished)
        return future

    @Slot(str, "QVariant")
    def _on_incoming(self, kind: str, payload: Any) -> None:
        p = payload or {}
        if kind == "levels":
            self.levelsChanged.emit()
        elif kind == "ui.callback":
            with self._callback_lock:
                cb, result = self._callbacks.pop(p["id"], (None, None))
            if cb:
                cb(result)
        elif kind == "ui.error":
            self.toast.emit(p.get("message", "error"), "error")
        elif kind == EventType.STATE_CHANGED:
            self._state, self._detail = p.get("state", "idle"), p.get("detail", "")
            self.stateChanged.emit()
        elif kind == EventType.USER_REQUEST:
            self._append("user", p.get("text", ""), modality=p.get("modality", "text"))
            self._streaming = ""
            self._pending_tools = []
            self.streamingChanged.emit()
        elif kind == EventType.RESPONSE_CHUNK:
            if p.get("retract"):
                self._streaming = ""
            else:
                self._streaming += p.get("text", "")
                self.tokenPulse.emit()
            self.streamingChanged.emit()
        elif kind == EventType.RESPONSE_GENERATED:
            if p.get("text"):
                self._append("assistant", p["text"], tools=list(self._pending_tools), ok=p.get("ok", True), ms=p.get("ms"))
            self._streaming = ""
            self.streamingChanged.emit()
        elif kind in (EventType.TOOL_STARTED, EventType.TOOL_COMPLETED, EventType.TOOL_FAILED):
            mark = {"tool.started": "…", "tool.completed": "✓", "tool.failed": "✗"}[kind]
            text = f"{mark} {p.get('summary', p.get('tool', ''))}"
            if kind != "tool.started":
                self._pending_tools.append(text)
            self.toolActivity.emit(text)
        elif kind == "task.updated":
            self._merge_task(p)
        elif kind in (EventType.HEALTH_CHANGED,):
            self._refresh_health()
        elif kind == EventType.APPROVAL_REQUIRED:
            self._approval = p
            self.approvalChanged.emit()
            self.windowCommand.emit("show")
        elif kind == "tool.approval_resolved":
            if self._approval.get("id") == p.get("id"):
                self._approval = {}
                self.approvalChanged.emit()
        elif kind == EventType.NOTIFICATION:
            self._notifications.insert(0, p)
            self._notifications = self._notifications[:100]
            if p.get("delivered"):
                self._unread += 1
            self.notificationsChanged.emit()
        elif kind == EventType.MEMORY_UPDATED:
            self.refreshMemories("")
        elif kind == "automation.changed" or kind == "automation.run_completed":
            self.refreshRoutines()
        elif kind == "voice.mode":
            self._voice_mode = p.get("mode", "off")
            self.voiceChanged.emit()
        elif kind == "control.command":
            cmd = p.get("command")
            if cmd in ("show", "hide", "toggle", "expand", "compact"):
                page = str(p.get("page", ""))
                self.windowCommand.emit(f"{cmd}:{page}" if cmd == "expand" and page else cmd)

    def _append(self, role: str, text: str, **extra: Any) -> None:
        self._conversation.append({"role": role, "text": text, "time": datetime.now().strftime("%H:%M"), **extra})
        self.conversationChanged.emit()

    def _merge_task(self, task: dict[str, Any]) -> None:
        tasks = [t for t in self._tasks if t.get("id") != task.get("id")]
        tasks.insert(0, task)
        self._tasks = tasks[:40]
        self.tasksChanged.emit()

    def _load_history(self) -> None:
        conv = self.rt.orchestrator.conversation
        for m in self.s.store.recent_messages(conv.conversation_id, 30):
            self._conversation.append({"role": m["role"], "text": m["content"], "time": m["created_at"][11:16]})

    def _refresh_health(self) -> None:
        self._health = [{"name": n, "status": h.status.value, "detail": h.detail} for n, h in sorted(self.s.state.health.items())]
        self.healthChanged.emit()

    # ── properties ───────────────────────────────────────────────────────
    @Property(str, notify=stateChanged)
    def state(self) -> str:
        return self._state

    @Property(str, notify=stateChanged)
    def stateDetail(self) -> str:
        return self._detail

    @Property(float, notify=levelsChanged)
    def micLevel(self) -> float:
        return self._mic

    @Property(float, notify=levelsChanged)
    def ttsLevel(self) -> float:
        return self._tts

    @Property(bool, notify=levelsChanged)
    def speechActive(self) -> bool:
        return self._speech

    @Property(str, notify=voiceChanged)
    def voiceMode(self) -> str:
        return self._voice_mode if self.rt.voice else "off"

    @Property(bool, notify=voiceChanged)
    def voiceRunning(self) -> bool:
        return self.rt.voice is not None

    @Property("QVariantList", notify=conversationChanged)
    def conversation(self) -> list:
        return list(self._conversation)

    @Property(str, notify=streamingChanged)
    def streamingText(self) -> str:
        return self._streaming

    @Property("QVariantList", notify=tasksChanged)
    def tasks(self) -> list:
        return self._tasks

    @Property(int, notify=tasksChanged)
    def activeTaskCount(self) -> int:
        return sum(1 for t in self._tasks if t.get("state") in ("planning", "running", "awaiting_approval", "created"))

    @Property("QVariantList", notify=healthChanged)
    def health(self) -> list:
        return self._health

    @Property("QVariantMap", notify=approvalChanged)
    def approval(self) -> dict:
        return self._approval

    @Property("QVariantList", notify=notificationsChanged)
    def notifications(self) -> list:
        return self._notifications

    @Property(int, notify=notificationsChanged)
    def unreadNotifications(self) -> int:
        return self._unread

    @Property("QVariantList", notify=memoriesChanged)
    def memories(self) -> list:
        return self._memories

    @Property("QVariantList", notify=routinesChanged)
    def routines(self) -> list:
        return self._routines

    @Property("QVariantList", notify=settingsChanged)
    def settingsPages(self) -> list:
        return self._settings

    @Property("QVariantMap", notify=settingsChanged)
    def ui(self) -> dict:
        import dataclasses

        return _jsonable(dataclasses.asdict(self.s.config.ui))

    @Property("QVariantList", notify=modelsChanged)
    def models(self) -> list:
        return self._models

    @Property(str, notify=modelsChanged)
    def activeModel(self) -> str:
        return self.s.models.active if self.s.models else ""

    @Property("QVariantMap", notify=diagnosticsChanged)
    def diagnostics(self) -> dict:
        return self._diagnostics

    @Property(str, notify=diagnosticsChanged)
    def graphicsApi(self) -> str:
        return self._graphics

    def set_graphics(self, description: str) -> None:
        self._graphics = description
        self.diagnosticsChanged.emit()

    @Property(str, constant=True)
    def version(self) -> str:
        from nexus import __version__

        return __version__

    # ── actions ──────────────────────────────────────────────────────────
    @Slot(str)
    def submit(self, text: str) -> None:
        text = text.strip()
        if text:
            self._run(self.rt.orchestrator.submit(text, modality="text"))

    @Slot()
    def cancel(self) -> None:
        async def go():
            if self.rt.voice:
                await self.rt.voice.interrupt("cancelled from UI")
            else:
                await self.rt.orchestrator.cancel("cancelled from UI")
        self._run(go())

    @Slot()
    def activateVoice(self) -> None:
        async def go():
            if not self.rt.voice:
                if not await self.rt.start_voice():
                    raise RuntimeError("voice could not start — see Diagnostics")
            await self.rt.voice.activate()
        self._run(go())

    @Slot(bool)
    def setVoiceEnabled(self, enabled: bool) -> None:
        async def go():
            if enabled:
                ok = await self.rt.start_voice()
                if not ok:
                    raise RuntimeError("voice could not start — see Diagnostics")
            else:
                await self.rt.stop_voice()
                self._voice_mode = "off"
        self._run(go(), lambda _: self.voiceChanged.emit())

    @Slot(str, bool)
    def answerApproval(self, request_id: str, approved: bool) -> None:
        self.loop.call_soon_threadsafe(self.s.approvals.resolve, request_id, approved)

    @Slot()
    def newConversation(self) -> None:
        self.rt.orchestrator.new_conversation()
        self._conversation.clear()
        self.conversationChanged.emit()

    @Slot()
    def markNotificationsRead(self) -> None:
        self._unread = 0
        self.notificationsChanged.emit()

    @Slot()
    def dismissNotifications(self) -> None:
        async def go():
            await self.s.notifications.dismiss()
            return await self.s.notifications.history(100, include_dismissed=False)
        self._run(go(), self._set_notifications)

    def _set_notifications(self, rows: list) -> None:
        self._notifications = _jsonable(rows)
        self._unread = 0
        self.notificationsChanged.emit()

    @Slot()
    def refreshNotifications(self) -> None:
        self._run(self.s.notifications.history(100), self._set_notifications)

    # memory
    @Slot(str)
    def refreshMemories(self, query: str) -> None:
        async def go():
            items = await (self.s.memory.search(query, limit=50) if query.strip() else self.s.memory.list(limit=300))
            return [m.to_dict() for m in items]
        self._run(go(), self._set_memories)

    def _set_memories(self, rows: list) -> None:
        self._memories = _jsonable(rows)
        self.memoriesChanged.emit()

    @Slot(str, str, str)
    def addMemory(self, content: str, kind: str, project: str) -> None:
        self._run(self.s.memory.add(content, kind=kind or "fact", project=project or None, source="user", importance=0.8),
                  lambda _: self.toast.emit("Memory saved", "info"))

    @Slot(int, str, str, bool)
    def updateMemory(self, memory_id: int, content: str, kind: str, pinned: bool) -> None:
        self._run(self.s.memory.update(memory_id, content=content, kind=kind, pinned=pinned))

    @Slot(int)
    def deleteMemory(self, memory_id: int) -> None:
        self._run(self.s.memory.delete(memory_id))

    @Slot(str)
    def clearMemories(self, kind: str) -> None:
        self._run(self.s.memory.clear(kind or None), lambda n: self.toast.emit(f"Cleared {n} memories", "info"))

    @Slot()
    def clearConversations(self) -> None:
        async def go():
            n = await self.s.store.call(self.s.store.clear_conversations)
            self.rt.orchestrator.new_conversation()
            return n
        self._run(go(), lambda n: (self._conversation.clear(), self.conversationChanged.emit(), self.toast.emit(f"Deleted {n} conversations", "info")))

    @Slot()
    def exportMemories(self) -> None:
        async def go():
            data = await self.s.memory.export()
            path = Path.home() / f"nexus-memories-{datetime.now():%Y%m%d-%H%M%S}.json"
            path.write_text(data, encoding="utf-8")
            path.chmod(0o600)
            return str(path)
        self._run(go(), lambda p: self.toast.emit(f"Exported to {p}", "info"))

    # tasks / routines
    @Slot()
    def refreshTasks(self) -> None:
        async def go():
            return [t.to_dict() for t in await self.s.tasks.recent(40)]
        self._run(go(), lambda rows: (setattr(self, "_tasks", _jsonable(rows)), self.tasksChanged.emit()))

    @Slot(str)
    def resumeTask(self, task_id: str) -> None:
        async def go():
            task = await self.s.tasks.get(task_id)
            if task is None:
                raise RuntimeError("task not found")
            done = "; ".join(f"{s['tool']}: {s['summary']}" for s in task.steps if s.get("ok"))
            prompt = f"Resume this interrupted task: {task.goal}" + (f"\nAlready completed: {done}" if done else "")
            await self.s.tasks.set_state(task_id, "cancelled", error="resumed as a new task")
            return await self.rt.orchestrator.submit(prompt)
        self._run(go())

    @Slot()
    def refreshRoutines(self) -> None:
        self._run(self.s.automation.list(), lambda rows: (setattr(self, "_routines", _jsonable(rows)), self.routinesChanged.emit()))

    @Slot(int)
    def runRoutine(self, routine_id: int) -> None:
        self._run(self.s.automation.run(routine_id, interactive=True), lambda r: self.toast.emit(r[1][:200] or "Ran routine", "info" if r[0] else "error"))

    @Slot(int, bool)
    def setRoutineEnabled(self, routine_id: int, enabled: bool) -> None:
        self._run(self.s.automation.set_enabled(routine_id, enabled))

    @Slot(int)
    def deleteRoutine(self, routine_id: int) -> None:
        self._run(self.s.automation.delete(routine_id))

    @Slot(str, result=str)
    def saveRoutineJson(self, text: str) -> str:
        from nexus.automation.engine import Routine

        try:
            routine = Routine.model_validate_json(text)
            self.s.automation.validate_safety(routine)
        except Exception as exc:
            return str(exc)[:400]
        self._run(self.s.automation.save(routine, created_by="user"), lambda rid: self.toast.emit(f"Routine #{rid} saved", "info"))
        return ""

    # models
    @Slot()
    def refreshModels(self) -> None:
        async def go():
            await self.s.models.refresh()
            out = []
            for m in self.s.models._installed:
                try:
                    caps = sorted((await self.s.provider.model_info(m.name)).capabilities)
                except Exception:
                    caps = []
                out.append({"name": m.name, "size": f"{m.size_bytes / 1e9:.1f} GB", "params": m.parameter_size, "caps": ", ".join(caps)})
            return out
        self._run(go(), lambda rows: (setattr(self, "_models", rows), self.modelsChanged.emit(), self.refreshSettings()))

    @Slot(str)
    def switchModel(self, name: str) -> None:
        async def go():
            info = await self.s.models.switch(name)
            save_user_settings({"ai": {"model": info.name}})
            self.s.config.ai.model = info.name
            return info.name
        self._run(go(), lambda n: (self.modelsChanged.emit(), self.toast.emit(f"Model: {n}", "info")))

    # settings
    @Slot()
    def refreshSettings(self) -> None:
        dynamic: dict[str, list[str]] = {}
        if self._models:
            names = [m["name"] for m in self._models]
            dynamic["ai.model"] = names
            dynamic["ai.fast_model"] = names
        try:
            from nexus.voice.audio_io import list_devices

            devs = list_devices()
            dynamic["voice.audio.input_device"] = [""] + devs["input"]
            dynamic["voice.audio.output_device"] = [""] + devs["output"]
        except Exception:
            pass
        self._settings = _jsonable(settings_schema.describe(self.s.config, dynamic))
        self.settingsChanged.emit()

    @Slot(str, "QVariant", result=str)
    def setSetting(self, key: str, raw: Any) -> str:
        """Validate + persist + apply. Returns an error message or ''."""
        try:
            value = settings_schema.parse_value(self.s.config, key, raw)
            save_user_settings(settings_schema.nested(key, value))
        except (ConfigError, ValueError, TypeError) as exc:
            return str(exc)[:300]
        settings_schema.apply_live(self.s.config, key, value)
        self._after_setting(key, value)
        self.refreshSettings()
        return "restart" if key in settings_schema.RESTART else ""

    def _after_setting(self, key: str, value: Any) -> None:
        s = self.s
        if key == "ai.model":
            self.switchModel(str(value))
        elif key == "voice.enabled":
            self.setVoiceEnabled(bool(value))
        elif key.startswith("security.") or key == "tools.disabled":
            from nexus.security.policy import PolicyEngine

            s.policy = PolicyEngine(s.config.security, s.config.tools.disabled)
        elif key == "voice.tts.volume" and self.rt.voice:
            self.rt.voice.player.volume = float(value)
        elif key == "voice.audio.vad_sensitivity" and self.rt.voice:
            self.rt.voice.segmenter.sensitivity = float(value)
        elif key in ("voice.wakeword.keyword", "voice.wakeword.aliases") and self.rt.voice:
            from nexus.voice.wake_word import KeywordMatcher

            self.rt.voice.matcher = KeywordMatcher(s.config.voice.wakeword.keyword, s.config.voice.wakeword.aliases)

    # diagnostics
    @Slot()
    def refreshDiagnostics(self) -> None:
        async def go():
            from nexus.app.bootstrap import startup_health
            from nexus.diagnostics.report import resource_snapshot

            results = await startup_health(self.rt.ctx)
            snap = await resource_snapshot(self.s)
            audit = self.s.audit.tail(30)
            return {
                "checks": [{"name": r.name, "status": r.status.value, "detail": r.detail, "ms": round(r.elapsed_ms)} for r in results],
                "resources": snap,
                "audit": list(reversed(audit)),
                "graphics": self._graphics,
                "paths": {k: str(getattr(self.s.config.paths, k)) for k in ("config_file", "database", "log_dir", "audit_log")},
            }
        self._run(go(), lambda d: (setattr(self, "_diagnostics", _jsonable(d)), self.diagnosticsChanged.emit(), self._refresh_health()))

    @Slot(str)
    def copyText(self, text: str) -> None:
        from PySide6.QtGui import QGuiApplication

        QGuiApplication.clipboard().setText(text)

    @Slot()
    def initialLoad(self) -> None:
        self._refresh_health()
        self.refreshModels()
        self.refreshSettings()
        self.refreshMemories("")
        self.refreshRoutines()
        self.refreshTasks()
        self.refreshNotifications()
        self.refreshDiagnostics()
