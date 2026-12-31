"""Live link between the NEXUS daemon and its Quickshell front end.

A Unix socket at $XDG_RUNTIME_DIR/nexus/shell.sock (directory 0700, socket
0600, peer uid checked with SO_PEERCRED; never TCP). Newline-delimited JSON
both ways:

  daemon → shell   {"t": "hello" | "state" | "level" | "voice" | "user" | "chunk" |
                     "retract" | "reply" | "tool" | "approval" | "approval_done" |
                     "heard" | "task" | "control" | "models" | "toast", ...}
  shell → daemon   {"cmd": "submit" | "cancel" | "activate" | "approve" | "voice" |
                     "new" | "model" | "models" | "hello", ...}

Commands from the shell go through the same paths as the old Qt window
(orchestrator.submit, ApprovalBroker.resolve, …), so policy and approval rules
are enforced by the backend exactly as before. The shell is only a view.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from nexus.app.control import _peer_uid
from nexus.core.events import Event, EventType
from nexus.core.paths import runtime_dir

if TYPE_CHECKING:
    from nexus.app.runtime import NexusRuntime

log = logging.getLogger("nexus.ui.shell")

SHELL_DIR = Path(__file__).parent / "shell"
MAX_LINE = 64 * 1024
LEVEL_HZ = 30


# Plain-language step labels for the capsule and card. {0} is the first quoted
# argument of the tool call (a URL, a query, a path…) when there is one.
STEP_LABELS: dict[str, str] = {
    "get_datetime": "Checking the time",
    "get_system_information": "Checking the system",
    "inspect_disk_usage": "Checking disk space",
    "inspect_processes": "Looking at running processes",
    "inspect_network_status": "Checking the network",
    "media_control": "Media: {0}",
    "now_playing": "Checking what's playing",
    "laptop_health": "Checking the laptop",
    "list_games": "Looking at your games",
    "phone_status": "Checking your phone",
    "phone_messages": "Reading your phone's messages",
    "do_not_disturb": "Do Not Disturb",
    "set_volume": "Volume: {0}",
    "wait": "Waiting",
    "run_command": "Running {0}",
    "open_url": "Opening {0}",
    "open_application": "Opening {0}",
    "open_path": "Opening {0}",
    "browser_list_tabs": "Looking at your tabs",
    "browser_switch_tab": "Switching to {0}",
    "browser_close_tab": "Closing tab {0}",
    "browser_read_page": "Reading the page",
    "browser_click": "Clicking {0}",
    "browser_type": "Typing into the page",
    "browser_press_key": "Pressing {0}",
    "browser_scroll": "Scrolling {0}",
    "browser_navigate": "Browser: {0}",
    "browser_search": "Searching for {0}",
    "play_youtube": "Finding {0} on YouTube",
    "draft_email": "Drafting the email",
    "send_email": "Sending the email",
    "list_windows": "Looking at your windows",
    "get_active_window": "Checking the focused window",
    "focus_window": "Focusing {0}",
    "close_window": "Closing {0}",
    "arrange_window": "Arranging the window",
    "switch_workspace": "Switching workspace",
    "move_window_to_workspace": "Moving the window",
    "list_workspaces": "Looking at workspaces",
    "list_applications": "Searching your apps",
    "type_text": "Typing",
    "send_shortcut": "Pressing {0}",
    "click_on_screen": "Clicking {0}",
    "mouse_click": "Clicking",
    "move_cursor": "Moving the pointer",
    "find_on_screen": "Looking for {0} on screen",
    "analyse_screen": "Looking at your screen",
    "read_screen_text": "Reading the screen",
    "save_screenshot": "Taking a screenshot",
    "analyse_image": "Looking at the image",
    "compare_images": "Comparing images",
    "list_directory": "Listing {0}",
    "search_files": "Searching files for {0}",
    "search_text": "Searching inside files for {0}",
    "read_file": "Reading {0}",
    "create_file": "Creating {0}",
    "edit_file": "Editing {0}",
    "make_directory": "Creating folder {0}",
    "move_path": "Moving {0}",
    "delete_path": "Moving {0} to the trash",
    "search_web": "Searching the web for {0}",
    "retrieve_webpage": "Reading {0}",
    "remember": "Remembering that",
    "search_memory": "Checking my memory",
    "forget_memory": "Forgetting that",
    "set_reminder": "Setting a reminder",
    "create_routine": "Creating a routine",
    "create_voice_routine": "Working out the routine's steps",
    "set_assistant_mode": "Switching modes",
    "list_routines": "Looking at routines",
    "run_routine": "Running the routine",
    "send_notification": "Sending a notification",
    "find_projects": "Finding your projects",
    "inspect_git_status": "Checking git status",
    "run_tests": "Running the tests",
    "write_code": "Writing {0}",
    "daily_briefing": "Putting your briefing together",
    "get_weather": "Checking the weather",
    "set_location": "Saving your location",
    "get_calendar": "Checking your calendar",
    "missed_notifications": "Checking what you missed",
    "activity_recap": "Looking back at your day",
    "watch_job": "Keeping an eye on {0}",
    "get_clipboard": "Reading the clipboard",
    "set_clipboard": "Copying to the clipboard",
    "set_brightness": "Adjusting brightness",
    "night_light": "Night light",
    "bluetooth_devices": "Checking Bluetooth",
    "bluetooth_connect": "Bluetooth: {0}",
    "bluetooth_power": "Bluetooth power",
    "wifi_networks": "Scanning Wi-Fi",
    "wifi_connect": "Switching Wi-Fi",
    "lock_screen": "Locking the screen",
    "sync_boot_theme": "Syncing the boot menu and login screen",
    "power_action": "Power: {0}",
    "phone": "Phone: {0}",
    "smart_home": "Smart home",
    "proactive_control": "Changing when I speak up",
    "code_with_claude": "Handing it to Claude Code",
    "check_project_dependencies": "Checking dependencies",
    "transcribe_audio": "Transcribing {0}",
    "update_plan": "Planning the steps",
}
_FIRST_ARG = re.compile(r"""=(?:'((?:[^'\\]|\\.)*)'|"((?:[^"\\]|\\.)*)"|(\d+))""")


def step_label(tool: str, summary: str) -> str:
    """Friendly text for a tool step; tools with their own describe() keep it."""
    if not summary.startswith(f"{tool}("):
        return summary
    template = STEP_LABELS.get(tool)
    if template is None:
        return tool.replace("_", " ").capitalize()
    m = _FIRST_ARG.search(summary)
    value = next((g for g in m.groups() if g), "") if m else ""
    if "{0}" in template:
        if not value:
            return template.replace(": {0}", "").replace(" {0}", "").replace("{0}", "").strip()
        value = value.replace("\\\"", "\"").replace("\\'", "'")
        value = value if len(value) <= 48 else value[:47] + "…"
        return template.format(value)
    return template


def socket_path() -> Path:
    return runtime_dir() / "shell.sock"


def _now() -> str:
    return datetime.now().strftime("%H:%M")


def _jsonable(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


class ShellServer:
    def __init__(self, runtime: "NexusRuntime") -> None:
        self.rt = runtime
        self.s = runtime.services
        self._server: asyncio.base_events.Server | None = None
        self._clients: set[asyncio.StreamWriter] = set()
        self._islands: set[asyncio.StreamWriter] = set()  # tide-island showing NEXUS
        self._unsubs: list[Any] = []
        self._levels = {"mic": 0.0, "tts": 0.0, "speech": False}
        self._levels_dirty = False
        self._ticker: asyncio.Task | None = None
        self._tasks: set[asyncio.Task] = set()
        self.client_connected = asyncio.Event()
        self._remotes: set[asyncio.StreamWriter] = set()  # phone app relays (not the on-screen shell)
        self._hud_open = False
        self._telemetry_task: asyncio.Task | None = None

    # ── lifecycle ────────────────────────────────────────────────────────
    async def start(self) -> None:
        path = socket_path()
        if path.exists():
            path.unlink()
        self._server = await asyncio.start_unix_server(self._handle, path=str(path), limit=MAX_LINE)
        os.chmod(path, 0o600)
        self._unsubs.append(self.s.bus.subscribe("*", self._on_event))
        self._ticker = asyncio.create_task(self._level_ticker())
        log.info("Shell socket at %s", path)

    async def stop(self) -> None:
        for u in self._unsubs:
            u()
        self._unsubs.clear()
        if self._ticker:
            self._ticker.cancel()
        self._hud_open = False
        if self._telemetry_task is not None:
            self._telemetry_task.cancel()
        for w in list(self._clients):
            w.close()
        self._clients.clear()
        if self._server:
            self._server.close()
            await self._server.wait_closed()
        try:
            socket_path().unlink()
        except FileNotFoundError:
            pass

    @property
    def clients(self) -> int:
        return len(self._clients)

    # ── connections ──────────────────────────────────────────────────────
    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if _peer_uid(writer) != os.getuid():
            writer.close()
            return
        self._clients.add(writer)
        # Only the NEXUS shell counts as "front end connected" (the daemon launches it otherwise);
        # tide-island also connects but identifies itself as an island straight away.
        asyncio.get_running_loop().call_later(
            0.8, lambda: writer in self._clients and writer not in self._islands and writer not in self._remotes
            and self.client_connected.set())
        try:
            await self._send(writer, await self.hello())
            while True:
                try:
                    line = await reader.readline()
                except (asyncio.LimitOverrunError, ValueError):
                    break
                if not line:
                    break
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(msg, dict):
                    try:
                        await self.command(msg, writer)
                    except Exception as exc:
                        log.exception("Shell command failed")
                        await self._send(writer, {"t": "toast", "kind": "error", "text": str(exc)[:200]})
        except (ConnectionError, OSError):
            pass
        finally:
            self._clients.discard(writer)
            self._remotes.discard(writer)
            writer.close()
            if writer in self._islands:
                self._islands.discard(writer)
                if not self._islands:
                    await self.broadcast({"t": "island", "present": False})

    async def _send(self, writer: asyncio.StreamWriter, msg: dict[str, Any]) -> None:
        try:
            writer.write(json.dumps(msg, default=str, separators=(",", ":")).encode() + b"\n")
            await asyncio.wait_for(writer.drain(), 2)
        except (ConnectionError, OSError, TimeoutError):
            self._clients.discard(writer)
            writer.close()

    async def broadcast(self, msg: dict[str, Any]) -> None:
        for w in list(self._clients):
            await self._send(w, msg)

    # ── snapshot ─────────────────────────────────────────────────────────
    async def hello(self) -> dict[str, Any]:
        s, rt = self.s, self.rt
        from nexus.companion import modes

        conv = []
        try:
            rows = await s.store.call(s.store.recent_messages, rt.orchestrator.conversation.conversation_id, 30)
            conv = [{"role": m["role"], "text": m["content"], "time": m["created_at"][11:16]} for m in rows
                    if m["role"] in ("user", "assistant") and m["content"]]
        except Exception:
            log.debug("history unavailable", exc_info=True)
        pending = s.approvals.pending
        tasks = []
        try:
            tasks = [t.to_dict() for t in await s.tasks.recent(15)]
        except Exception:
            pass
        ui, voice_cfg = s.config.ui, s.config.voice
        return _jsonable({
            "t": "hello",
            "state": s.state.state.value,
            "detail": "",
            "voiceRunning": rt.voice is not None,
            "island": bool(self._islands),
            "mode": modes.current(s),
            "cuteEnabled": s.config.modes.cute_enabled,
            "timers": self._timer_items(),
            "micMuted": bool(getattr(s.extras.get("mic"), "muted", False)),
            "islandEnabled": ui.island,
            "voice": rt.voice.mode if rt.voice else "off",
            "voiceEnabled": voice_cfg.enabled,
            "wakeWord": voice_cfg.wakeword.keyword,
            "name": s.config.general.assistant_name,
            "wakeEnabled": voice_cfg.wakeword.enabled,
            "model": s.models.active if s.models else "",
            "conversation": conv,
            "approval": pending[-1].to_dict() if pending else None,
            "tasks": tasks,
            "library": [i.snapshot() for i in await s.extras["library"].list()] if s.extras.get("library") else [],
            "agentSchedules": s.extras["agent_schedules"].snapshot() if s.extras.get("agent_schedules") else [],
            "agents": [r.snapshot() for r in s.extras["agent"].list()[:10]] if s.extras.get("agent") else [],
            "health": [{"name": n, "status": h.status.value, "detail": h.detail} for n, h in sorted(s.state.health.items())],
            "position": ui.shell_position,
            "accent": ui.accent,
            "adaptiveColors": ui.adaptive_colors,
            "reduceMotion": ui.reduce_motion,
            "hudOnWake": ui.hud_on_wake,
            "hudBoot": ui.hud_boot,
            "hudSounds": ui.hud_sounds,
            "version": _version(),
            "configFile": str(s.config.paths.config_file),
            "away": s.extras["away"].info() if s.extras.get("away") else {"on": False},
            "remote": self._remote_info(),
            "offline": s.config.general.offline,
        })

    def _remote_info(self) -> dict[str, Any]:
        s = self.rt.services
        srv = s.extras.get("remote")
        if srv is None:
            return {"enabled": s.config.remote.enabled, "running": False, "devices": []}
        return {"enabled": True, "running": True, "url": srv.url(), "listen": s.config.remote.listen,
                "connected": sorted({x.device.id for x in srv.sessions}),
                "devices": [{"id": d.id, "name": d.name, "paired": round(d.paired * 1000), "lastSeen": round(d.last_seen * 1000),
                             "canApprove": d.can_approve} for d in srv.devices.list()]}

    async def _remote_command(self, msg: dict[str, Any], writer: asyncio.StreamWriter) -> None:
        action = str(msg.get("action", ""))
        srv = self.rt.services.extras.get("remote")
        if not action:  # the phone app's relay introducing itself
            self._remotes.add(writer)
            return
        if writer in self._remotes:
            return  # a phone can't pair more phones or unpair others
        if srv is None:
            await self._send(writer, {"t": "toast", "kind": "info",
                                      "text": "The phone app is off: set [remote] enabled = true, or run nexus --setup-phone"})
            return
        if action == "pair":
            await self._send(writer, {"t": "remote_pair", **srv.pair_info()})
            return
        if action == "revoke":
            if srv.devices.revoke(str(msg.get("id", ""))):
                srv.disconnect(str(msg.get("id", "")))
                self.rt.services.audit.record(event="remote_unpaired", device_id=str(msg.get("id", "")))
        elif action == "approvals":
            srv.devices.set_can_approve(str(msg.get("id", "")), bool(msg.get("on")))
        await self.broadcast({"t": "remote", **self._remote_info()})

    def _timer_items(self) -> list[dict[str, Any]]:
        timers = self.rt.services.extras.get("timers")
        if timers is None:
            return []
        return [{"id": t.id, "label": t.label or ("Focus" if t.kind == "focus" else "Timer"), "kind": t.kind,
                 "ends_at": round(t.ends_at * 1000), "seconds": t.seconds} for t in timers.list()]

    # ── bus → shell ──────────────────────────────────────────────────────
    def _on_event(self, e: Event) -> None:
        if not self._clients:
            return
        t, p = str(e.type), e.payload
        if t == "voice.level":
            if p.get("source") == "mic":
                self._levels["mic"] = round(float(p.get("level", 0)), 3)
                self._levels["speech"] = bool(p.get("speech", False))
            else:
                self._levels["tts"] = round(float(p.get("level", 0)), 3)
            self._levels_dirty = True
            return
        msg = self._translate(t, p)
        if msg is not None:
            self._broadcast_soon(msg)
            if t == "assistant.mode":  # a new personality starts a fresh conversation
                self._broadcast_soon({"t": "cleared"})

    async def _stream_telemetry(self) -> None:
        from nexus.ui.telemetry import Telemetry

        tel = getattr(self, "_telemetry", None) or Telemetry()
        self._telemetry = tel
        try:
            while self._hud_open and self._clients:
                await self.broadcast(_jsonable({"t": "sys", **await tel.snapshot()}))
                await asyncio.sleep(1.5)
        except Exception as exc:
            log.debug("HUD telemetry stopped: %s", exc)

    async def _selftest(self, writer: asyncio.StreamWriter, text: str) -> None:
        """Speak ``text`` with the *local* voice (never the paid cloud one, never out loud) and feed
        it to the running voice engine as if the microphone heard it: real speech-to-text, wake
        word, request and spoken reply. Only text goes in, so it can do no more than typing can."""
        voice = getattr(self.rt, "voice", None)
        if voice is None or not text:
            await self._send(writer, {"t": "selftest", "ok": False, "error": "voice is off" if voice is None else "no text"})
            return
        try:
            import numpy as np

            tts = getattr(voice.tts, "local", None) or voice.tts
            audio = np.asarray(await tts.synthesize(text), dtype=np.float32).reshape(-1)
            rate = int(tts.sample_rate)
            n = int(len(audio) * 16000 / rate)
            audio16 = np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio).astype(np.float32)
            pad = np.zeros(4000, dtype=np.float32)          # a quarter second of quiet either side
            audio16 = np.concatenate([pad, audio16, pad])
            # The wake word is checked on its own and reported (a synthetic voice isn't yours, so a
            # miss there says little); the request then goes in as if NEXUS were already awake.
            keyword = voice.cfg.wakeword.keyword.capitalize() + "."
            head = await voice._transcribe(audio16, prompt=keyword)
            wake_ok = bool(voice.matcher.match(head).detected)
            await self._send(writer, {"t": "selftest", "ok": True, "phase": "injected", "seconds": round(n / 16000, 2),
                                      "voice": type(tts).__name__, "wakeHeard": head, "wakeOk": wake_ok})
            await voice._set_mode("listen")
            await voice._on_utterance(audio16, "listen")
        except Exception as exc:
            log.warning("Self-test failed: %s", exc)
            await self._send(writer, {"t": "selftest", "ok": False, "error": str(exc)})

    def _broadcast_soon(self, msg: dict[str, Any]) -> None:
        task = asyncio.get_running_loop().create_task(self.broadcast(_jsonable(msg)))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _translate(self, t: str, p: dict[str, Any]) -> dict[str, Any] | None:
        if t == "assistant.renamed":
            return {"t": "name", "name": p.get("name", "NEXUS"), "wakeWord": p.get("wakeWord", "")}
        if t == EventType.STATE_CHANGED:
            return {"t": "state", "state": p.get("state", "idle"), "detail": str(p.get("detail", ""))[:200]}
        if t == "assistant.mode":
            return {"t": "mode", "mode": p.get("mode", "")}
        if t == "timers.changed":
            return {"t": "timers", "items": p.get("items", [])}
        if t == "mic.muted":
            return {"t": "mic", "muted": bool(p.get("muted")), "volume": p.get("volume", 0)}
        if t == "voice.mode":
            return {"t": "voice", "mode": p.get("mode", "off"), "running": self.rt.voice is not None}
        if t == EventType.USER_REQUEST:
            return {"t": "user", "text": p.get("text", ""), "modality": p.get("modality", "text"), "time": _now()}
        if t == EventType.RESPONSE_CHUNK:
            return {"t": "retract"} if p.get("retract") else {"t": "chunk", "text": p.get("text", "")}
        if t == "assistant.proactive":
            return {"t": "proactive", "text": p.get("text", ""), "kind": p.get("kind", ""), "urgent": bool(p.get("urgent")), "time": _now()}
        if t == EventType.RESPONSE_GENERATED:
            return {"t": "reply", "text": p.get("text", ""), "ok": p.get("ok", True), "ms": p.get("ms"), "time": _now()}
        if t in (EventType.TOOL_STARTED, EventType.TOOL_COMPLETED, EventType.TOOL_FAILED):
            phase = t.split(".")[-1]
            tool = str(p.get("tool", ""))
            label = step_label(tool, str(p.get("summary") or tool))
            if phase == "failed" and p.get("result"):
                label = f"{label} — {str(p['result'])[:120]}"
            return {"t": "tool", "phase": phase, "tool": tool, "summary": label[:200]}
        if t == EventType.APPROVAL_REQUIRED:
            return {"t": "approval", **p}
        if t == "tool.approval_resolved":
            return {"t": "approval_done", "id": p.get("id"), "approved": bool(p.get("approved"))}
        if t == EventType.SPEECH_RECOGNIZED:
            return {"t": "heard", "text": p.get("text", "")}
        if t == EventType.WAKE_WORD_DETECTED:
            return {"t": "wake"}
        if t == "task.updated":
            return {"t": "task", "task": p}
        if t == EventType.HEALTH_CHANGED:
            return {"t": "health", "items": [{"name": n, "status": h.status.value, "detail": h.detail}
                                             for n, h in sorted(self.s.state.health.items())]}
        if t == "control.command":
            return {"t": "control", "command": p.get("command", ""), "page": p.get("page", "")}
        if t == EventType.CLOUD_REQUEST:
            if p.get("phase") == "sending":
                files = self.s.extras.get("library_in_request") or []
                extra = f", including parts of: {', '.join(files[:4])}" if files else ""
                return {"t": "toast", "kind": "info", "text": f"☁ Sending this to {p.get('provider')}/{p.get('model')} (cloud model){extra}"}
            return None
        if t == "ui.point":
            return {"t": "point", **{k: p.get(k) for k in ("monitor", "x", "y", "w", "h", "label")}}
        if t == "observe.changed":
            return {"t": "observe", "on": bool(p.get("on")), "goal": p.get("goal", ""), "ends_at": p.get("ends_at", 0)}
        if t == "clipping.changed":
            return {"t": "clipping", "on": bool(p.get("on"))}
        if t == "ui.toast":
            return {"t": "toast", "kind": str(p.get("kind", "info")), "text": str(p.get("text", ""))[:300]}
        if t == "away.changed":
            return {"t": "away", **p}
        if t == "remote.changed":
            return {"t": "remote", **self._remote_info()}
        if t == "ui.card":
            return {"t": "card", "card": p, "time": _now()}
        if t == "library.changed":
            return {"t": "library", "items": p.get("items", [])}
        if t == "library.used":
            return {"t": "library_used", "items": p.get("items", [])}
        if t == "agent.schedules":
            return {"t": "agent_schedules", "items": p.get("items", [])}
        if t == EventType.AGENT_UPDATE:
            return {"t": "agent", "run": p.get("run")}
        if t == "ai.stats":
            return {"t": "stats", **{k: v for k, v in p.items() if isinstance(v, (int, float, str))}}
        return None

    async def _level_ticker(self) -> None:
        last_zero = True
        while True:
            await asyncio.sleep(1 / LEVEL_HZ)
            if not self._levels_dirty or not self._clients:
                continue
            self._levels_dirty = False
            quiet = self._levels["mic"] < 0.01 and self._levels["tts"] < 0.01
            if quiet and last_zero:
                continue  # don't stream silence
            last_zero = quiet
            await self.broadcast({"t": "level", **self._levels})

    # ── shell → backend ──────────────────────────────────────────────────
    async def _library_command(self, msg: dict[str, Any], writer: asyncio.StreamWriter) -> None:
        """Memory page → library: add files (dropped or picked), notes, rename, tag, toggle, delete, view."""
        from nexus.memory.library import LibraryError

        lib = self.s.extras.get("library")
        if lib is None:
            await self._send(writer, {"t": "toast", "kind": "error", "text": "The Memory library isn't available"})
            return
        action = str(msg.get("action", ""))
        item_id = int(msg.get("id", 0) or 0)

        async def add_paths(paths: list[str]) -> None:
            added, errors = 0, []
            for raw in paths[:50]:
                path = raw[7:] if raw.startswith("file://") else raw
                from urllib.parse import unquote

                path = unquote(path)
                try:
                    self.s.policy.guard.resolve(path)  # only folders NEXUS may read
                    await lib.add_file(Path(path))
                    added += 1
                except (LibraryError, PermissionError, OSError) as exc:
                    errors.append(f"{Path(path).name}: {exc}")
                except Exception as exc:  # PermissionDenied from the guard and anything unexpected
                    errors.append(f"{Path(path).name}: {exc}")
            if added:
                await self._send(writer, {"t": "toast", "kind": "success", "text": f"Added {added} item{'s' if added != 1 else ''}; indexing locally"})
            for e in errors[:5]:
                await self._send(writer, {"t": "toast", "kind": "error", "text": f"Couldn't add {e}"})

        try:
            if action == "add":
                await add_paths([str(x) for x in msg.get("paths", [])])
            elif action == "pick":
                import shutil as _sh

                if not _sh.which("zenity"):
                    await self._send(writer, {"t": "toast", "kind": "warning", "text": "The file picker needs zenity; drag files onto the Memory page instead"})
                    return
                proc = await asyncio.create_subprocess_exec(
                    "zenity", "--file-selection", "--multiple", "--separator=\n", "--title=Add to NEXUS memory",
                    "--file-filter=Documents and images | *.pdf *.docx *.txt *.md *.csv *.xlsx *.png *.jpg *.jpeg *.webp",
                    "--file-filter=All files | *", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
                out, _ = await proc.communicate()
                paths = [x for x in out.decode().splitlines() if x.strip()]
                if paths:
                    await add_paths(paths)
            elif action == "note":
                await lib.add_note(str(msg.get("text", "")), title=str(msg.get("title", "")))
                await self._send(writer, {"t": "toast", "kind": "success", "text": "Note saved to memory"})
            elif action == "rename":
                await lib.rename(item_id, str(msg.get("title", "")))
            elif action == "tags":
                await lib.set_tags(item_id, [str(t) for t in msg.get("tags", [])])
            elif action == "toggle":
                await lib.set_enabled(item_id, bool(msg.get("enabled", True)))
            elif action == "delete":
                await lib.delete(item_id)
            elif action == "view":
                await self._send(writer, {"t": "library_text", "id": item_id, "text": await lib.text_of(item_id)})
            elif action == "list":
                items = await lib.list(str(msg.get("query", "")))
                await self._send(writer, {"t": "library_search" if msg.get("query") else "library",
                                          "items": [i.snapshot() for i in items], "query": msg.get("query", "")})
        except LibraryError as exc:
            await self._send(writer, {"t": "toast", "kind": "error", "text": str(exc)})

    async def _memories_command(self, msg: dict[str, Any], writer: asyncio.StreamWriter) -> None:
        """Memory page → remembered facts: list, search, pin, edit, delete."""
        mem = self.s.memory
        if mem is None:
            return
        action, mid = str(msg.get("action", "list")), int(msg.get("id", 0) or 0)
        if action == "delete":
            await mem.delete(mid)
        elif action == "pin":
            await mem.update(mid, pinned=bool(msg.get("pinned", True)))
        elif action == "edit" and str(msg.get("content", "")).strip():
            await mem.update(mid, content=str(msg["content"]).strip()[:2000])
        query = str(msg.get("query", "")).strip()
        rows = await mem.search(query, limit=40, touch=False) if query else await mem.list(limit=200)
        await self._send(writer, {"t": "memories", "query": query,
                                  "items": [{"id": m.id, "kind": m.kind, "content": m.content, "pinned": m.pinned,
                                             "source": m.source, "created": m.created_at[:10]} for m in rows]})

    async def command(self, msg: dict[str, Any], writer: asyncio.StreamWriter) -> None:
        cmd = str(msg.get("cmd", ""))
        rt, s = self.rt, self.s
        if cmd == "hello":
            await self._send(writer, await self.hello())
        elif cmd == "island":
            # tide-island connected and will show NEXUS; the shell hides its corner capsule
            if s.config.ui.island and writer not in self._islands:
                self._islands.add(writer)
                await self.broadcast({"t": "island", "present": True})
        elif cmd == "mode":
            from nexus.companion import modes

            try:
                name = await modes.switch(s, str(msg.get("name", "toggle")))
            except ValueError as exc:
                await self._send(writer, {"t": "toast", "kind": "warning", "text": f"Can't switch: {exc}"})
            else:
                await self._send(writer, {"t": "toast", "kind": "info", "text": modes.CONFIRM[name]})
        elif cmd == "library":
            await self._library_command(msg, writer)
        elif cmd == "remote":
            await self._remote_command(msg, writer)
        elif cmd == "rename":
            from nexus.companion import naming

            try:
                new = await naming.rename(s, name=str(msg.get("name", "")), also=[str(a) for a in msg.get("also", [])][:8])
            except ValueError as exc:
                await self._send(writer, {"t": "toast", "kind": "error", "text": f"Can't use that name: {exc}"})
            else:
                await self._send(writer, {"t": "toast", "kind": "info", "text": f"Renamed to {new}"})
        elif cmd == "away_idle":  # the shell's idle monitor while away: nobody at the laptop
            mode = s.extras.get("away")
            if mode is not None:
                await mode.screen_idle()
        elif cmd == "away":
            mode = s.extras.get("away")
            if mode is None:
                await self._send(writer, {"t": "toast", "kind": "error", "text": "Away mode isn't available"})
            elif msg.get("on"):
                await mode.enter(by="laptop")
            else:
                await mode.leave(by="laptop")
        elif cmd == "memories":
            await self._memories_command(msg, writer)
        elif cmd == "agent":
            eng = s.extras.get("agent")
            action, run_id = str(msg.get("action", "")), str(msg.get("id", ""))
            if eng is None:
                await self._send(writer, {"t": "toast", "kind": "error", "text": "Agent mode isn't running"})
            elif action == "start":
                goal = str(msg.get("goal", "")).strip()
                try:
                    if len(goal) >= 5:
                        await eng.start(goal)
                except RuntimeError as exc:
                    await self._send(writer, {"t": "toast", "kind": "warning", "text": str(exc)})
            elif action == "unschedule" and s.extras.get("agent_schedules"):
                await s.extras["agent_schedules"].remove(run_id)
            elif action in ("pause", "resume", "stop"):
                await getattr(eng, action)(run_id)
            elif action == "list":
                await self._send(writer, {"t": "agents", "runs": [r.snapshot() for r in eng.list()[:10]]})
        elif cmd == "panel":
            await self.broadcast({"t": "control", "command": "show" if msg.get("open", True) else "hide", "page": ""})
        elif cmd == "submit":
            text = str(msg.get("text", "")).strip()[:4000]
            if text:
                self._spawn(rt.orchestrator.submit(text, modality="text"))
        elif cmd == "explain":
            from nexus.security.secrets import contains_secret
            from nexus.ui.selection import build_request, read_selection

            text = await read_selection()
            if not text:
                await self._send(writer, {"t": "toast", "kind": "info", "text": "Highlight some text first, then press SUPER+X"})
            elif contains_secret(text):
                await self._send(writer, {"t": "toast", "kind": "error", "text": "That looks like a password or key, so I won't send it to the model"})
            else:
                self._spawn(rt.orchestrator.submit(build_request(text), modality="text"))
        elif cmd == "cancel":
            if rt.voice:
                await rt.voice.stand_by("cancelled from the shell")
            else:
                await rt.orchestrator.cancel("cancelled from the shell")
        elif cmd == "activate":
            if rt.voice is None and not await rt.start_voice():
                await self._send(writer, {"t": "toast", "kind": "error", "text": "Voice could not start — run `nexus --diagnose`."})
                return
            await rt.voice.activate()
        elif cmd == "approve":
            s.approvals.resolve(str(msg.get("id", "")), bool(msg.get("approved")))
        elif cmd == "voice":
            if msg.get("enabled"):
                ok = await rt.start_voice()
                if not ok:
                    await self._send(writer, {"t": "toast", "kind": "error", "text": "Voice could not start — run `nexus --diagnose`."})
            else:
                await rt.stop_voice()
            await self.broadcast({"t": "voice", "mode": rt.voice.mode if rt.voice else "off", "running": rt.voice is not None})
        elif cmd == "new":
            rt.orchestrator.new_conversation()
            await self.broadcast({"t": "cleared"})
        elif cmd == "models":
            await s.models.refresh()
            await self._send(writer, {"t": "models", "models": self._chat_models(), "active": s.models.active})
        elif cmd == "model":
            from nexus.core.config import save_user_settings

            info = await s.models.switch(str(msg.get("name", ""))[:200])
            save_user_settings({"ai": {"model": info.name}})
            s.config.ai.model = info.name
            await self.broadcast({"t": "models", "models": self._chat_models(), "active": info.name})
            await self.broadcast({"t": "toast", "kind": "info", "text": f"Model: {info.name}"})
        elif cmd == "hud":  # the HUD is showing: stream system numbers for its rings
            self._hud_open = bool(msg.get("open"))
            if self._hud_open and (self._telemetry_task is None or self._telemetry_task.done()):
                self._telemetry_task = asyncio.create_task(self._stream_telemetry())
        elif cmd == "selftest":  # nexus --selftest: hear a phrase through the real voice pipeline
            task = asyncio.create_task(self._selftest(writer, str(msg.get("text") or "")[:160]))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        elif cmd == "hud_pref":  # the HUD's own switches in Settings: wake-word HUD, start-up, sounds
            key = {"on_wake": "hud_on_wake", "boot": "hud_boot", "sounds": "hud_sounds"}.get(str(msg.get("key")))
            if key is not None:
                from nexus.remote.setup import set_toml_key

                on = bool(msg.get("on"))
                set_toml_key(s.config.paths.config_file, "ui", key, on)
                setattr(s.config.ui, key, on)
                await self.broadcast({"t": "hud_prefs", "hudOnWake": s.config.ui.hud_on_wake,
                                      "hudBoot": s.config.ui.hud_boot, "hudSounds": s.config.ui.hud_sounds})
        elif cmd == "idle":
            activity = self.s.extras.get("activity")
            if activity is not None:
                await activity.set_idle(bool(msg.get("idle")))
        elif cmd == "config":
            path = s.config.paths.config_file
            if not path.exists():
                from nexus.core.config import dump_defaults

                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(dump_defaults(), encoding="utf-8")
                path.chmod(0o600)
            from nexus.platform import opener as _op

            opener = _op()
            if opener is None:
                await self._send(writer, {"t": "toast", "kind": "error", "text": f"Open {path} in your editor"})
            else:
                subprocess.Popen([opener, str(path)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
                await self._send(writer, {"t": "toast", "kind": "info", "text": f"Opened {path} — restart NEXUS after editing"})
        else:
            await self._send(writer, {"t": "toast", "kind": "error", "text": f"unknown command {cmd[:40]!r}"})

    def _chat_models(self) -> list[str]:
        """Installed models you can chat with (embedding models are hidden)."""
        return sorted(m.name for m in self.s.models._installed if "embed" not in m.name.lower())

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)


def _version() -> str:
    from nexus import __version__

    return __version__
