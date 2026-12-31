"""Away mode: the laptop at minimum power, NEXUS and its agents still working for your phone.

Entering it (from the sidebar, the phone app, `nexus --away on`, or "I'm heading out"):
  * power-saver profile (powerprofilesctl), keyboard backlight off;
  * the screen locks and turns off;
  * the microphone, wake word and GPU speech server stop; the model is unloaded after each
    request, so the graphics card can power down between requests;
  * the laptop is kept awake, even with the lid shut, so the phone can reach it;
  * a battery budget: on battery below ``away.min_battery`` %, running agents pause and the
    phone is told. Close to empty, NEXUS stops holding the laptop awake, so it can sleep.
Leaving it (unlock the laptop, tap "I'm back" on the phone, or `nexus --away off`) puts every
setting back the way it was. Nothing is changed permanently: all of it is runtime state.
"""

from __future__ import annotations

import asyncio
import glob
import logging
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nexus.core import process
from nexus.platform import IS_MAC

log = logging.getLogger("nexus.away")

CHECK_EVERY = 30.0
SCREEN_IDLE_S = 30  # the Away screen shows this long after the last key press, then the screen is off
CRITICAL_BATTERY = 7


# ── power readings ───────────────────────────────────────────────────────
def _read(path: str) -> str:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""


def power_status(sys_class: str = "/sys/class/power_supply") -> dict[str, Any]:
    """Battery %, charging, watts drawn, on AC, and the power profile."""
    out: dict[str, Any] = {"battery": None, "charging": False, "ac": None, "watts": None, "profile": _profile()}
    if IS_MAC:
        try:
            text = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=3).stdout
        except (OSError, subprocess.SubprocessError):
            return out
        m = re.search(r"(\d+)%;\s*(\w+)", text)
        if m:
            out["battery"] = int(m.group(1))
            out["charging"] = m.group(2).lower() in ("charging", "charged")
        out["ac"] = "AC Power" in text
        return out
    for dev in sorted(glob.glob(f"{sys_class}/*")):
        kind = _read(f"{dev}/type")
        if kind == "Mains":
            out["ac"] = _read(f"{dev}/online") == "1" or bool(out["ac"])
        elif kind == "Battery" and _read(f"{dev}/scope") != "Device":  # not a mouse's battery
            cap = _read(f"{dev}/capacity")
            if cap.isdigit():
                out["battery"] = int(cap)
            status = _read(f"{dev}/status")
            out["charging"] = status in ("Charging", "Full")
            p = _read(f"{dev}/power_now")
            if p.isdigit():
                watts = int(p) / 1e6
            else:
                i, v = _read(f"{dev}/current_now"), _read(f"{dev}/voltage_now")
                watts = int(i) * int(v) / 1e12 if i.isdigit() and v.isdigit() else None
            if watts is not None and status == "Discharging":
                out["watts"] = round(watts, 1)
    return out


def _profile() -> str:
    exe = shutil.which("powerprofilesctl")
    if not exe:
        return ""
    try:
        return subprocess.run([exe, "get"], capture_output=True, text=True, timeout=3).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _kbd_leds() -> list[str]:
    return [Path(p).name for p in glob.glob("/sys/class/leds/*kbd_backlight*")]


async def screen_power(desktop: Any, on: bool) -> bool:
    name = getattr(desktop, "name", "")
    try:
        if IS_MAC:
            if not on:
                return (await process.run(["pmset", "displaysleepnow"], timeout=5)).ok
            return (await process.run(["caffeinate", "-u", "-t", "2"], timeout=5)).ok
        if name.lower().startswith("hyprland") and hasattr(desktop, "act"):
            state = "on" if on else "off"
            await desktop.act(("dpms", state), f'hl.dsp.dpms({{action = "{state}"}})')
            return True
        if "kde" in name.lower() and shutil.which("kscreen-doctor"):
            return (await process.run(["kscreen-doctor", "--dpms", "on" if on else "off"], timeout=5)).ok
    except Exception as exc:
        log.info("Couldn't turn the screen %s: %s", "on" if on else "off", exc)
    return False


@dataclass
class _Saved:
    profile: str = ""
    voice: bool = False
    stt_server: bool = False
    keep_alive: str = ""
    kbd: dict[str, str] = field(default_factory=dict)


class AwayMode:
    def __init__(self, services: Any, runtime: Any) -> None:
        self.s = services
        self.rt = runtime
        self.cfg = services.config.away
        self.on = False
        self.since = 0.0
        self.by = ""
        self.steps: list[str] = []
        self.paused_agents: list[str] = []
        self.energy_wh = 0.0
        self._saved = _Saved()
        self._inhibit: subprocess.Popen | None = None
        self._task: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        self._seen_locked = False
        self._last_sample = 0.0
        self._released_awake = False

    # ── what the phone and the lock screen show ──────────────────────────
    def info(self) -> dict[str, Any]:
        agents = self.s.extras.get("agent")
        running = len(agents.active()) if agents else 0
        return {"on": self.on, "since": round(self.since * 1000), "by": self.by, "steps": self.steps,
                "energyWh": round(self.energy_wh, 2), "agentsRunning": running, "pausedAgents": len(self.paused_agents),
                "minBattery": self.cfg.min_battery}

    def lock_line(self) -> str:
        parts = ["󰒲  Away mode"]
        srv = self.s.extras.get("remote")
        if srv is not None and srv.sessions:
            parts.append("phone connected")
        agents = self.s.extras.get("agent")
        n = len(agents.active()) if agents else 0
        if n:
            parts.append(f"{n} agent{'s' if n != 1 else ''} working")
        p = power_status()
        if p["battery"] is not None:
            parts.append(f"{p['battery']} %" + (f" · {p['watts']} W" if p["watts"] else ""))
        return "  ·  ".join(parts)

    # ── on / off ─────────────────────────────────────────────────────────
    async def enter(self, by: str = "") -> bool:
        async with self._lock:
            if self.on:
                return False
            self.on, self.since, self.by, self.steps = True, time.time(), by or "you", []
            self.paused_agents, self.energy_wh, self._seen_locked = [], 0.0, False
            self._released_awake, self._last_sample = False, time.time()
            sv = self._saved = _Saved()
            s, c = self.s, self.cfg

            if c.stop_listening and self.rt.voice is not None:
                sv.voice = True
                await self._step("microphone off", self.rt.stop_voice())
            stt = s.stt
            if c.stop_listening and stt is not None and getattr(stt, "uses_gpu", False) and getattr(stt, "running", False):
                sv.stt_server = True
                await self._step("speech server stopped (GPU free)", stt.stop())
            if c.unload_models and s.models is not None:
                sv.keep_alive = s.config.ai.keep_alive
                try:
                    s.config.ai.keep_alive = "20s"
                except Exception:
                    sv.keep_alive = ""
                await self._step("model unloaded between requests", self._unload())
            if c.close_browser:
                await self._step("NEXUS's browser closed (reopens when needed)", self._close_browser())
            if c.power_profile and shutil.which("powerprofilesctl"):
                sv.profile = _profile()
                if sv.profile and sv.profile != c.power_profile:
                    await self._step(f"{c.power_profile} profile", self._run(["powerprofilesctl", "set", c.power_profile]))
            if c.dim_keyboard and shutil.which("brightnessctl"):
                for led in _kbd_leds():
                    sv.kbd[led] = _read(f"/sys/class/leds/{led}/brightness") or "0"
                if sv.kbd:
                    await self._step("keyboard light off", self._kbd(dict.fromkeys(sv.kbd, "0")))
            if c.keep_awake:
                self._hold_awake()
            wakes = False
            dim = c.screen_off and c.screen != "off"
            self._dimmed_from, self._wake_set = "", False
            if dim:
                await self._step("screen dimmed (the Away screen stays up)", self._dim_backlight())
            elif c.screen_off:
                wakes = self._wake_set = await self._wake_on_input(True)
                if wakes:
                    self.steps.append("wakes on any key")
            if c.lock:
                await self._step("screen locked", self._lock_screen())
            if dim:
                pass
            elif c.screen_off and wakes:
                # the Away screen stays up until nobody has touched the laptop for SCREEN_IDLE_S
                # (the shell's idle monitor says so); a fallback timer covers a missing shell
                self._idle_seen = False
                self._screen_task = asyncio.create_task(self._screen_fallback(), name="away-screen")
                self.steps.append(f"screen off after {SCREEN_IDLE_S} s idle")
            elif c.screen_off:
                await asyncio.sleep(1.5)  # let the lock screen come up first
                if await screen_power(s.desktop, False):
                    self.steps.append("screen off")
            self._task = asyncio.create_task(self._watch(), name="away-mode")
            log.info("Away mode on (%s): %s", self.by, ", ".join(self.steps))
            s.audit.record(event="away_mode", on=True, by=self.by, steps=self.steps)
        await self._publish()
        return True

    async def leave(self, by: str = "") -> bool:
        async with self._lock:
            if not self.on:
                return False
            self.on = False
            if self._task is not None and self._task is not asyncio.current_task():
                self._task.cancel()
            self._task = None
            if getattr(self, "_screen_task", None) is not None:
                self._screen_task.cancel()
                self._screen_task = None
            sv, s = self._saved, self.s
            self._release_awake()
            if sv.kbd:
                await self._quiet(self._kbd(sv.kbd))
            if sv.profile and sv.profile != self.cfg.power_profile:
                await self._quiet(self._run(["powerprofilesctl", "set", sv.profile]))
            if sv.keep_alive:
                try:
                    s.config.ai.keep_alive = sv.keep_alive
                except Exception:
                    pass
            if getattr(self, "_dimmed_from", ""):
                await self._quiet(self._run(["brightnessctl", "-q", "-c", "backlight", "set", self._dimmed_from]))
                self._dimmed_from = ""
            if self.cfg.screen_off:
                await screen_power(s.desktop, True)
            if getattr(self, "_wake_set", False):
                await self._quiet(self._wake_on_input(False))
                self._wake_set = False
            if sv.stt_server and s.stt is not None:
                await self._quiet(s.stt.start())
            if sv.voice:
                await self._quiet(self.rt.start_voice())
            for run_id in self.paused_agents:  # the budget paused them; carry on
                agents = s.extras.get("agent")
                if agents is not None:
                    await self._quiet(agents.resume(run_id))
            self._write_status("Away mode is off  ·  welcome back")
            mins = int((time.time() - self.since) // 60)
            log.info("Away mode off (%s) after %d min, %.2f Wh", by or "you", mins, self.energy_wh)
            s.audit.record(event="away_mode", on=False, by=by or "you", minutes=mins, energy_wh=round(self.energy_wh, 2))
        await self._publish()
        return True

    # ── helpers ──────────────────────────────────────────────────────────
    async def _step(self, label: str, aw: Any) -> None:
        try:
            ok = await aw
        except Exception as exc:
            log.info("Away mode: %s failed: %s", label, exc)
            return
        if ok is not False:
            self.steps.append(label)

    @staticmethod
    async def _quiet(aw: Any) -> None:
        try:
            await aw
        except Exception as exc:
            log.info("Away mode: restoring failed: %s", exc)

    @staticmethod
    async def _run(argv: list[str]) -> bool:
        return (await process.run(argv, timeout=10)).ok

    async def _kbd(self, values: dict[str, str]) -> bool:
        ok = True
        for led, v in values.items():
            ok = await self._run(["brightnessctl", "-q", "-d", led, "set", v]) and ok
        return ok

    async def _dim_backlight(self) -> bool:
        """Turn the backlight down, remembering where it was (restored on the way back)."""
        if not shutil.which("brightnessctl"):
            return False
        r = await process.run(["brightnessctl", "-m", "-c", "backlight"], timeout=5)
        fields = r.stdout.strip().split(",") if r.ok else []
        if len(fields) < 3 or not fields[2].isdigit():
            return False
        pct = max(1, min(100, int(self.cfg.dim_percent)))
        if len(fields) >= 4 and fields[3].rstrip("%").isdigit() and int(fields[3].rstrip("%")) <= pct:
            return True  # already this dim: leave it
        self._dimmed_from = fields[2]
        return await self._run(["brightnessctl", "-q", "-c", "backlight", "set", f"{pct}%"])

    async def _unload(self) -> bool:
        provider = self.s.provider
        try:
            loaded = await provider.loaded_models()
        except Exception:
            loaded = []
        for m in loaded:
            await provider.unload(m.name)
        return True

    async def _lock_screen(self) -> bool:
        from nexus.companion import lockscreen
        from nexus.tools.devices import LockScreen

        if lockscreen.locker_running():
            return True
        if self.cfg.styled_lock and await self._away_lock():
            return True
        res = await LockScreen().run(None, None)
        return bool(getattr(res, "ok", True))

    HYPR_WAKE = ("key_press_enables_dpms", "mouse_move_enables_dpms")

    async def _wake_on_input(self, on: bool) -> bool:
        """Hyprland doesn't switch a screen back on by itself unless these are set: without them a
        screen NEXUS turned off stays black until the password is typed blind. Runtime only."""
        if IS_MAC or not str(getattr(self.s.desktop, "name", "")).lower().startswith("hyprland") or not shutil.which("hyprctl"):
            return False  # macOS, KDE: the system wakes the display on input itself
        if on:
            self._saved_wake = {}
            for opt in self.HYPR_WAKE:
                r = await process.run(["hyprctl", "getoption", f"misc:{opt}"], timeout=3)
                self._saved_wake[opt] = "true" in r.stdout.split("\n")[0] if r.ok else False
        values = {opt: (True if on else getattr(self, "_saved_wake", {}).get(opt, False)) for opt in self.HYPR_WAKE}
        lua = "hl.config({ misc = { " + ", ".join(f"{k} = {str(v).lower()}" for k, v in values.items()) + " } })"
        r = await process.run(["hyprctl", "eval", lua], timeout=3)
        if not (r.ok and r.stdout.strip() == "ok"):  # pre-Lua Hyprland
            for k, v in values.items():
                r = await process.run(["hyprctl", "keyword", f"misc:{k}", str(v).lower()], timeout=3)
        return r.ok

    async def _screen_fallback(self) -> None:
        await asyncio.sleep(SCREEN_IDLE_S * 3)
        if not getattr(self, "_idle_seen", True):
            await self.screen_idle()

    async def screen_idle(self) -> None:
        """Nobody has touched the laptop for a while (the shell's idle monitor): screen off again."""
        from nexus.companion import lockscreen

        self._idle_seen = True
        if self.on and self.cfg.screen_off and self.cfg.screen == "off" and lockscreen.locker_running():
            await screen_power(self.s.desktop, False)

    async def _close_browser(self) -> bool:
        """Quit NEXUS's own background browser (~250 MB, steady wakeups). Never your everyday Zen,
        never while an agent works or something is playing; it relaunches on the next request."""
        b = self.s.browser
        if b is None or not getattr(b, "own_profile", False):
            return False
        agents = self.s.extras.get("agent")
        if agents is not None and agents.active():
            return False
        if shutil.which("playerctl"):
            r = await process.run(["playerctl", "-a", "status"], timeout=3)
            if r.ok and "Playing" in r.stdout:
                return False
        return await b.quit()

    # ── the Away screen (Hyprland + hyprlock) ───────────────────────────
    def _status_path(self) -> Path:
        from nexus.core.paths import runtime_dir

        return runtime_dir() / "away-status.txt"

    def status_line(self) -> str:
        """Battery, power draw, agents, phone and time away, as the Away screen shows them."""
        p = power_status()
        parts: list[str] = []
        bat = p["battery"]
        if bat is not None:
            icon = "󰂄" if p["charging"] else "󰁺" if bat <= 15 else "󰁾" if bat <= 50 else "󰂀" if bat <= 85 else "󰁹"
            parts.append(f"{icon} {bat} %" + (f"  {p['watts']:.1f} W" if p["watts"] else ""))
        agents = self.s.extras.get("agent")
        n = len(agents.active()) if agents else 0
        parts.append(f"󰚩 {n} agent{'s' if n != 1 else ''} working" if n else "󰚩 agents idle")
        srv = self.s.extras.get("remote")
        if srv is not None:
            parts.append("󰄜 phone connected" if srv.sessions else "󰄜 phone ready")
        mins = int((time.time() - self.since) // 60) if self.since else 0
        parts.append(f"󰔟 away {mins // 60} h {mins % 60:02d} min" if mins >= 60 else f"󰔟 away {mins} min")
        if self.paused_agents:
            parts.append(f"⏸ {len(self.paused_agents)} paused (battery)")
        return "  ·  ".join(parts)

    def running_lines(self) -> list[str]:
        """What NEXUS is busy with: agents, background jobs, timers and what's playing."""
        out: list[str] = []
        agents = self.s.extras.get("agent")
        for run in (agents.active() if agents else [])[:2]:
            goal = str(getattr(run, "goal", "") or "an agent task")
            goal = goal if len(goal) <= 60 else goal[:59] + "…"
            out.append(f"󰚩  {goal}" + ("  (paused)" if getattr(run, "state", "") == "paused" else ""))
        live = getattr(self.s.tasks, "_live", {}) if self.s.tasks is not None else {}
        for task in list(live.values())[:2]:
            goal = str(getattr(task, "goal", ""))
            if goal:
                out.append(f"󰐊  {goal if len(goal) <= 60 else goal[:59] + '…'}")
        timers = self.s.extras.get("timers")
        for t in (timers.list() if timers else [])[:2]:
            out.append(f"󰔛  {t.describe().split(' ', 1)[-1]}")
        if shutil.which("playerctl"):
            try:
                r = subprocess.run(["playerctl", "metadata", "--format", "{{status}}\t{{artist}}\t{{title}}"],
                                   capture_output=True, text=True, timeout=2)
                status, artist, title = (r.stdout.strip().split("\t") + ["", "", ""])[:3]
                if status == "Playing" and title:
                    song = f"{title} · {artist}" if artist else title
                    out.append(f"󰎈  {song if len(song) <= 60 else song[:59] + '…'}")
            except (OSError, subprocess.SubprocessError):
                pass
        return out[:4] or ["Nothing running right now"]

    def _write_status(self, text: str | None = None) -> None:
        for path, body in ((self._status_path(), text if text is not None else self.status_line()),
                           (self._status_path().with_name("away-now.txt"), "" if text is not None else "\n".join(self.running_lines()))):
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(".tmp")
                tmp.write_text(body + "\n")
                tmp.chmod(0o600)
                tmp.replace(path)
            except OSError as exc:
                log.debug("Couldn't write the Away status: %s", exc)

    async def _palette(self) -> dict[str, Any]:
        """The wallpaper and its accent, from the sidebar's palette script (same colours as the UI)."""
        script = Path(__file__).resolve().parent.parent / "ui" / "shell" / "palette.py"
        r = await process.run(["python3", "-I", str(script)], timeout=5)
        try:
            import json

            data = json.loads(r.stdout) if r.ok else {}
        except ValueError:
            data = {}
        return data if data.get("ok") else {}

    async def _away_lock(self) -> bool:
        """Lock with NEXUS's own Away screen; False (and the normal lock is used) where it can't."""
        from nexus.companion import lockscreen
        from nexus.core.paths import runtime_dir

        if IS_MAC or not shutil.which("hyprlock") or not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
            return False
        template = Path(__file__).with_name("away-hyprlock.conf")
        if not template.is_file():
            return False
        pal = await self._palette()
        accent = str(pal.get("accent", "#0a84ff")).lstrip("#")[:6]
        if not re.fullmatch(r"[0-9a-fA-F]{6}", accent):
            accent = "0a84ff"
        wall = str(pal.get("path", ""))
        background = ""
        if wall and Path(wall).is_file() and "\n" not in wall:
            # the wallpaper, dimmed: decoded once, no blur passes
            background = f"    path = {wall}\n    blur_passes = 0\n    brightness = 0.22\n    contrast = 0.9\n    vibrancy = 0"
        self._write_status()
        conf = (template.read_text().replace("@ACCENT@", accent.lower()).replace("@BACKGROUND@", background)
                .replace("@STATUS@", str(self._status_path()))
                .replace("@NOW@", str(self._status_path().with_name("away-now.txt"))))
        path = runtime_dir() / "away-hyprlock.conf"
        path.write_text(conf)
        path.chmod(0o600)
        process.spawn_detached(["hyprlock", "--config", str(path)])
        for _ in range(20):  # it must actually be locked; otherwise the normal lock screen takes over
            await asyncio.sleep(0.1)
            if lockscreen.locker_running():
                return True
        log.warning("The Away lock screen didn't start; using the normal one")
        return False

    def _hold_awake(self) -> None:
        if IS_MAC:
            argv = ["caffeinate", "-i", "-s", "-w", str(os.getpid())]
            label = "kept awake (plugged in)"
        elif shutil.which("systemd-inhibit"):
            argv = ["systemd-inhibit", "--what=sleep:idle:handle-lid-switch", "--who=NEXUS",
                    "--why=Away mode: reachable from your phone", "--mode=block", "sleep", "infinity"]
            label = "kept awake (lid can close)"
        else:
            return
        try:
            self._inhibit = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                             stderr=subprocess.DEVNULL, start_new_session=True)
            self.steps.append(label)
        except OSError as exc:
            log.info("Away mode: couldn't keep the laptop awake: %s", exc)

    def _release_awake(self) -> None:
        if self._inhibit is not None and self._inhibit.poll() is None:
            self._inhibit.terminate()
            try:
                self._inhibit.wait(3)
            except subprocess.TimeoutExpired:
                self._inhibit.kill()
        self._inhibit = None

    async def _publish(self) -> None:
        from nexus.core.events import Event

        await self.s.bus.publish(Event("away.changed", self.info(), source="away"))

    async def _tell(self, text: str) -> None:
        from nexus.core.events import Event

        await self.s.bus.publish(Event("assistant.proactive", {"text": text, "kind": "away", "urgent": True}, source="away"))

    # ── while away ───────────────────────────────────────────────────────
    async def _watch(self) -> None:
        from nexus.companion import lockscreen

        ticks = 0
        while self.on:
            await asyncio.sleep(3)
            ticks += 1
            locked = await asyncio.to_thread(lockscreen.locker_running)
            if locked:
                self._seen_locked = True
            elif self._seen_locked:  # unlocked at the laptop: you're back
                asyncio.create_task(self.leave(by="unlock"))
                return
            if ticks % int(CHECK_EVERY / 3) == 0:
                await self._budget()

    async def _budget(self) -> None:
        await asyncio.to_thread(self._write_status)
        p = await asyncio.to_thread(power_status)
        now = time.time()
        if p["watts"]:
            self.energy_wh += p["watts"] * (now - self._last_sample) / 3600
        self._last_sample = now
        bat, on_battery = p["battery"], p["ac"] is False or (p["ac"] is None and not p["charging"])
        if bat is None or not on_battery:
            return
        agents = self.s.extras.get("agent")
        if bat < self.cfg.min_battery and agents is not None:
            paused = [r.id for r in agents.active() if r.state in ("running", "planning")]
            for run_id in paused:
                if await agents.pause(run_id):
                    self.paused_agents.append(run_id)
            if paused:
                await self._tell(f"Battery at {bat} %: I've paused {len(paused)} agent{'s' if len(paused) != 1 else ''} "
                                 "to save power. Plug the laptop in, or leave Away mode to resume.")
                await self._publish()
        if bat <= CRITICAL_BATTERY and not self._released_awake:
            self._released_awake = True
            self._release_awake()
            await self._tell(f"Battery at {bat} %: I'm letting the laptop sleep so it doesn't run flat.")
