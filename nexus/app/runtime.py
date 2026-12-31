"""Assembles and runs all backend subsystems for any frontend."""

from __future__ import annotations

import asyncio
import importlib.util
import logging
from typing import Any

from nexus.ai.model_manager import ModelManager
from nexus.ai.ollama_provider import OllamaProvider
from nexus.app.bootstrap import AppContext, startup_health
from nexus.app.services import Services
from nexus.core.events import Event, EventType
from nexus.core.orchestrator import Orchestrator
from nexus.core.state import ComponentHealth, HealthStatus
from nexus.core.tasks import TaskManager
from nexus.desktop.applications import ApplicationIndex
from nexus.desktop.base import make_desktop
from nexus.memory.manager import MemoryManager
from nexus.memory.store import Store
from nexus.security.approval import ApprovalBroker
from nexus.security.audit import AuditLog
from nexus.security.policy import PolicyEngine
from nexus.tools.builtin import build_registry

log = logging.getLogger("nexus.runtime")


class NexusRuntime:
    def __init__(self, ctx: AppContext) -> None:
        self.ctx = ctx
        cfg = ctx.config
        store = Store(cfg.paths.database)
        from nexus.ai.router import RouterProvider

        provider = RouterProvider(OllamaProvider(cfg.ai.base_url, cfg.ai.timeout_seconds), cfg.ai,
                                  cfg.paths.state_dir / "cloud_usage.json", on_cloud=self._announce_cloud)
        models = ModelManager(provider, cfg.ai)
        from nexus.core import offline

        offline.set_offline(cfg.general.offline)
        self.services = Services(
            config=cfg,
            bus=ctx.bus,
            state=ctx.state,
            policy=PolicyEngine(cfg.security, cfg.tools.disabled),
            approvals=ApprovalBroker(ctx.bus, timeout=cfg.security.approval_timeout_seconds),
            audit=AuditLog(cfg.paths.audit_log),
            store=store,
            provider=provider,
            models=models,
            tasks=TaskManager(store, ctx.bus),
            memory=MemoryManager(store, cfg.memory, ctx.bus, models),
            desktop=make_desktop(cfg.ui.desktop),
            apps=ApplicationIndex(),
        )
        self.services.memory.follow_mode(self.services)  # cute and normal mode keep separate notes
        self._optional_subsystems()
        self.registry = build_registry(cfg.tools.plugin_paths)
        self.orchestrator = Orchestrator(self.services, self.registry)
        self.services.extras["orchestrator"] = self.orchestrator  # for channels started by a tool (WhatsApp)
        self.voice: Any = None
        self._started = False

    def _announce_cloud(self, info: dict) -> None:
        """Tell the UI a request is leaving the computer (shown in the panel)."""
        import asyncio

        from nexus.core.events import Event, EventType

        try:
            asyncio.get_running_loop().create_task(self.ctx.bus.publish(Event(EventType.CLOUD_REQUEST, info)))
        except RuntimeError:
            pass
        if info.get("phase") == "sending":
            log.info("Cloud request → %s/%s", info.get("provider"), info.get("model"))

    def _optional_subsystems(self) -> None:
        s = self.services
        from nexus.notifications.manager import NotificationManager
        from nexus.automation.engine import AutomationEngine
        from nexus.vision.perception import Perception
        from nexus.voice.stt import make_stt

        s.notifications = NotificationManager(s)
        s.automation = AutomationEngine(s)
        s.perception = Perception(s)
        s.stt = make_stt(s.config.voice.stt)
        if s.config.browser.enabled:
            from nexus.desktop.browser import Browser

            s.browser = Browser(s.config.browser, s.desktop)

    async def _wait_for_model(self, every: float = 5.0, give_up: float = 600.0) -> None:
        """Ollama wasn't there at start-up: when it appears, warm the model up and turn
        semantic memory on, so nothing stays degraded until the next restart."""
        s = self.services
        loop = asyncio.get_running_loop()
        deadline = loop.time() + give_up
        while loop.time() < deadline:
            await asyncio.sleep(every)
            try:
                status = await s.models.status()
            except Exception:
                continue
            if not status.available:
                continue
            log.info("Model %s ready now (%s)", status.active, status.detail)
            if s.config.ai.warm_up:
                self._warm = asyncio.create_task(self.orchestrator.warm_up())
            if s.memory is not None and not s.memory.embedding_model:
                try:
                    await s.memory.start()
                    await s.state.set_health(ComponentHealth(
                        "memory", HealthStatus.OK,
                        f"semantic search via {s.memory.embedding_model}" if s.memory.embedding_model
                        else "keyword search only (no embedding model)"))
                except Exception:
                    log.exception("Memory restart failed")
            return
        log.warning("Ollama still unreachable after %.0f s; replies will fail until it's running", give_up)

    async def start(self, *, with_voice: bool = False) -> None:
        s = self.services
        s.bus.bind_loop(asyncio.get_running_loop())
        await startup_health(self.ctx)

        status = await s.models.status()
        if status.available:
            log.info("Model %s ready (%s)", status.active, status.detail)
            if s.config.ai.warm_up:  # loads weights + caches the prompt prefix while the rest starts
                self._warm = asyncio.create_task(self.orchestrator.warm_up())
        else:
            log.warning("Model unavailable: %s", status.detail)
            # at boot Ollama often starts after NEXUS (it waits for the network): keep looking
            self._model_watch = asyncio.create_task(self._wait_for_model(), name="wait-for-model")

        await asyncio.to_thread(s.apps.refresh)
        try:
            await s.memory.start()
            await s.state.set_health(ComponentHealth(
                "memory", HealthStatus.OK,
                f"semantic search via {s.memory.embedding_model}" if s.memory.embedding_model else "keyword search only (no embedding model)",
            ))
        except Exception as exc:
            log.exception("Memory start failed")
            await s.state.set_health(ComponentHealth("memory", HealthStatus.DEGRADED, str(exc)))

        interrupted = await s.tasks.mark_interrupted_on_startup()
        if interrupted:
            log.info("%d task(s) were interrupted by the last shutdown", len(interrupted))

        if s.desktop.available:
            s.desktop.watch_events(self._on_hyprland_event)

        # "stop listening": the voice engine asks, the runtime shuts it down in its own
        # task (stopping it from inside its own handler would cancel the caller).
        s.bus.subscribe("voice.mute_requested", self._on_mute_requested)
        s.bus.subscribe("assistant.mode", self._on_mode_changed)

        if s.notifications:
            await s.notifications.start()
        if s.automation and s.config.automation.enabled:
            await s.automation.start(self.orchestrator)

        if s.config.ui.quickshell_mirror:
            from nexus.ui.quickshell_mirror import QuickshellMirror

            self._mirror = QuickshellMirror(s.bus)

        await self._start_companion()

        if s.config.mcp.servers:
            from nexus.tools.mcp import McpManager

            mcp = s.extras["mcp"] = McpManager(s, self.registry)
            try:
                await mcp.start()
            except Exception:
                log.exception("MCP servers failed to start")

        if s.config.companion.discord_client_id.strip().isdigit():
            from nexus.companion.discord_presence import DiscordPresence

            s.extras["discord"] = DiscordPresence(s, s.config.companion.discord_client_id.strip())
            await s.extras["discord"].start()

        from nexus.agent.engine import AgentEngine

        from nexus.memory.library import Library

        s.extras["library"] = Library(s)
        try:
            await s.extras["library"].open()
        except Exception:
            log.exception("The Memory library couldn't open; continuing without it")
            s.extras.pop("library", None)
        s.extras["agent"] = AgentEngine(s, self.registry)
        from nexus.agent.schedule import AgentScheduler

        s.extras["agent_schedules"] = AgentScheduler(s.extras["agent"])
        await s.extras["agent_schedules"].start()

        if s.config.whatsapp.enabled and not s.config.general.offline:
            from nexus.channels.whatsapp import WhatsAppBot

            bot = WhatsAppBot(s, self.orchestrator)
            try:
                log.info("WhatsApp bot: %s", await bot.start())
                s.extras["whatsapp"] = bot
            except Exception as exc:
                log.warning("WhatsApp bot didn't start: %s", exc)
                await bot.stop()

        if s.config.general.check_for_updates and not s.config.general.offline:
            from nexus.companion.updates import UpdateChecker

            s.extras["updates"] = UpdateChecker(s)
            await s.extras["updates"].start()

        if with_voice and s.config.voice.enabled:
            await self.start_voice()

        self._started = True
        await s.bus.publish(Event(EventType.APP_STARTED, {"tools": len(self.registry.all())}))

    async def _start_companion(self) -> None:
        """Notification listener, activity tracker and the proactive engine."""
        s = self.services
        c = s.config.companion
        try:
            from nexus.companion.activity import ActivityTracker
            from nexus.companion.listener import NotificationListener
            from nexus.companion.proactive import Proactive

            if c.listen_to_notifications:
                listener = NotificationListener(s, c.notification_memory)
                await listener.start()
                s.extras["listener"] = listener
            activity = ActivityTracker(s)
            await activity.start()
            s.extras["activity"] = activity
            proactive = Proactive(s, self.orchestrator, listener=s.extras.get("listener"), activity=activity)
            await proactive.start()
            s.extras["proactive"] = proactive
        except Exception:
            log.exception("Companion features failed to start")
        try:
            from nexus.companion.timers import Timers
            from nexus.voice.mic_watch import MicWatcher

            timers = Timers(s)
            await timers.start()
            s.extras["timers"] = timers
            mic = MicWatcher(s)
            await mic.start()
            s.extras["mic"] = mic
        except Exception:
            log.exception("Timers / microphone watcher failed to start")

    async def start_voice(self) -> bool:
        from nexus.voice.engine import VoiceEngine

        if self.voice is not None:
            return True
        try:
            await self.services.stt.start()
            self.voice = VoiceEngine(self.services, self.orchestrator)
            await self.voice.start()
            self.services.extras["voice"] = self.voice
            return True
        except Exception as exc:
            log.exception("Voice engine failed to start")
            self.voice = None
            await self.services.state.set_health(ComponentHealth("voice", HealthStatus.UNAVAILABLE, str(exc)))
            return False

    async def stop_voice(self) -> None:
        if self.voice is not None:
            await self.voice.stop()
            self.voice = None
            self.services.extras.pop("voice", None)

    def _on_mode_changed(self, e: Event) -> None:
        """A new personality starts a fresh conversation (a small model imitates whatever
        voice is in the history, so the old persona would leak into the new one), and a
        different speech engine needs voice restarted so it loads."""
        self.orchestrator.new_conversation()
        if not (e.payload.get("engine_changed") and self.voice is not None):
            return

        async def restart() -> None:
            for _ in range(40):  # let it finish saying "Okay, normal mode." first
                if self.voice is None or not self.voice.busy:
                    break
                await asyncio.sleep(0.25)
            await self.stop_voice()
            await self.start_voice()
            log.info("Voice restarted for the %s speech engine", self.services.config.voice.tts.engine)

        task = asyncio.create_task(restart())
        self._mute_tasks = getattr(self, "_mute_tasks", set())
        self._mute_tasks.add(task)
        task.add_done_callback(self._mute_tasks.discard)

    def _on_mute_requested(self, _e: Event) -> None:
        async def _mute() -> None:
            await self.stop_voice()
            log.info("Voice turned off on request (microphone closed)")
            await self.services.bus.publish(Event("voice.mode", {"mode": "off"}, source="runtime"))

        task = asyncio.get_running_loop().create_task(_mute())
        self._mute_tasks = getattr(self, "_mute_tasks", set())
        self._mute_tasks.add(task)
        task.add_done_callback(self._mute_tasks.discard)

    async def _on_hyprland_event(self, name: str, data: str) -> None:
        if name in ("openwindow", "closewindow", "activewindow", "workspace"):
            await self.services.bus.publish(Event(f"desktop.{name}", {"data": data[:300]}, source="hyprland"))

    async def stop(self) -> None:
        from nexus.app.daemon import bounded

        s = self.services
        await bounded("stopping event", s.bus.publish(Event(EventType.APP_STOPPING)))
        await bounded("current request", self.orchestrator.cancel("shutting down"))
        await bounded("voice", self.stop_voice())
        for key in ("proactive", "listener", "activity", "timers", "mic", "updates", "discord"):
            part = s.extras.pop(key, None)
            if part is not None:
                await bounded(key, part.stop())
        if s.extras.get("agent_schedules"):
            await bounded("agent schedules", s.extras.pop("agent_schedules").stop())
        if s.extras.get("agent"):
            await bounded("agents", s.extras.pop("agent").shutdown())
        if s.extras.get("whatsapp"):
            await bounded("whatsapp", s.extras.pop("whatsapp").stop())  # closes the tunnel too
        if s.extras.get("observer"):
            await bounded("screen watch", s.extras.pop("observer").stop(quiet=True))
        if s.extras.get("clipper"):
            await bounded("clipper", s.extras.pop("clipper").stop())  # the replay buffer never outlives NEXUS
        if s.extras.get("call_mic"):
            s.extras.pop("call_mic").stop()  # remove the virtual microphone
        if s.extras.get("mcp"):
            await bounded("mcp", s.extras.pop("mcp").close())
        for job in list(s.extras.get("watches", ())):
            job.cancel()
        if getattr(self, "_mirror", None):
            self._mirror.stop()
        if s.automation:
            await bounded("automation", s.automation.stop())
        await bounded("desktop", s.desktop.stop())
        if s.browser:
            await bounded("browser", s.browser.close())
        if s.stt:
            await bounded("speech recognition", s.stt.stop())
        await bounded("pending work", self.orchestrator.drain())
        if s.provider:
            await bounded("model provider", s.provider.close())
        s.store.close()
