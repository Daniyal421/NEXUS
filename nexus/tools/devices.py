"""Device control: screen/keyboard brightness, night light, Bluetooth, Wi-Fi, power,
your phone (KDE Connect) and smart home (Home Assistant)."""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Literal

import httpx
from pydantic import Field

from nexus.core import process
from nexus.security.policy import Assessment, PermissionDenied, RiskLevel
from nexus.tools.base import Tool, ToolArgs, ToolResult


def _have(*cmds: str) -> tuple[bool, str]:
    missing = [c for c in cmds if not shutil.which(c)]
    return (False, f"{', '.join(missing)} not installed") if missing else (True, "")


async def _run(argv: list[str], timeout: float = 15) -> tuple[bool, str]:
    r = await process.run(argv, timeout=timeout)
    return r.returncode == 0, (r.stdout or r.stderr).strip()


# ── brightness / night light ─────────────────────────────────────────────
class SetBrightness(Tool):
    name = "set_brightness"
    description = "Screen or keyboard backlight brightness: set a percentage or go up/down."
    category = "system"
    risk = RiskLevel.REVERSIBLE

    class Args(ToolArgs):
        target: Literal["screen", "keyboard"] = "screen"
        percent: int | None = Field(None, ge=1, le=100, description="Exact level")
        change: Literal["up", "down"] | None = None

    def available(self, services):
        return _have("brightnessctl")

    def describe(self, args):
        return f"{args.target} brightness " + (f"{args.percent}%" if args.percent else args.change or "?")

    async def run(self, args, ctx):
        cls = ["--class=backlight"] if args.target == "screen" else ["--device=*kbd_backlight*"]
        if args.percent is not None:
            value = f"{args.percent}%" if args.target == "screen" else str(max(0, round(args.percent / 100 * 3)))
        elif args.change:
            value = ("10%+" if args.change == "up" else "10%-") if args.target == "screen" else ("1+" if args.change == "up" else "1-")
        else:
            ok, out = await _run(["brightnessctl", *cls, "-m", "info"])
            return ToolResult.success(f"{args.target} brightness: {out.split(',')[3] if ok and out.count(',') >= 3 else out}")
        ok, out = await _run(["brightnessctl", *cls, "-m", "set", value])
        if not ok:
            return ToolResult.failure(out or "brightnessctl failed")
        level = out.split(",")[3] if out.count(",") >= 3 else value
        return ToolResult.success(f"{args.target.capitalize()} brightness now {level}")


class NightLight(Tool):
    name = "night_light"
    description = "Warm night-light screen tint on or off (hyprsunset)."
    category = "system"
    risk = RiskLevel.REVERSIBLE

    class Args(ToolArgs):
        on: bool = True
        temperature: int = Field(4000, ge=1500, le=6500, description="Kelvin; lower is warmer")

    def available(self, services):
        return _have("hyprsunset")

    async def run(self, args, ctx):
        await process.run(["pkill", "-x", "hyprsunset"], timeout=5)
        if not args.on:
            return ToolResult.success("Night light off")
        process.spawn_detached(["hyprsunset", "--temperature", str(args.temperature)])
        await asyncio.sleep(0.4)
        return ToolResult.success(f"Night light on ({args.temperature} K)")


# ── Bluetooth ────────────────────────────────────────────────────────────
async def _bt_devices() -> list[dict]:
    ok, out = await _run(["bluetoothctl", "devices", "Paired"])
    devices = []
    for line in out.splitlines():
        m = re.match(r"Device ([0-9A-F:]{17}) (.+)", line.strip())
        if m:
            _, info = await _run(["bluetoothctl", "info", m.group(1)], timeout=5)
            devices.append({"mac": m.group(1), "name": m.group(2), "connected": "Connected: yes" in info})
    return devices


class BluetoothDevices(Tool):
    name = "bluetooth_devices"
    description = "List paired Bluetooth devices (headphones, speakers, controllers) and whether they're connected."
    category = "system"

    def available(self, services):
        return _have("bluetoothctl")

    async def run(self, args, ctx):
        _, power = await _run(["bluetoothctl", "show"], timeout=5)
        devices = await _bt_devices()
        on = "Powered: yes" in power
        return ToolResult.success(f"Bluetooth {'on' if on else 'off'}; {len(devices)} paired device(s)", {"powered": on, "devices": devices})


class BluetoothConnect(Tool):
    name = "bluetooth_connect"
    description = "Connect or disconnect a paired Bluetooth device by (part of) its name, e.g. 'Airdopes'. Turns Bluetooth on if needed."
    category = "system"
    risk = RiskLevel.REVERSIBLE
    timeout = 30.0

    class Args(ToolArgs):
        device: str = Field(min_length=1, description="Name or part of it")
        connect: bool = True

    def available(self, services):
        return _have("bluetoothctl")

    def describe(self, args):
        return f"{'connect' if args.connect else 'disconnect'} {args.device}"

    async def run(self, args, ctx):
        devices = await _bt_devices()
        match = [d for d in devices if args.device.casefold() in d["name"].casefold()]
        if not match:
            names = ", ".join(d["name"] for d in devices) or "none"
            return ToolResult.failure(f"No paired device matching {args.device!r} (paired: {names})")
        d = match[0]
        if args.connect:
            await _run(["bluetoothctl", "power", "on"], timeout=5)
        ok, out = await _run(["bluetoothctl", "connect" if args.connect else "disconnect", d["mac"]], timeout=25)
        if not ok or "Failed" in out:
            tail = out.splitlines()[-1] if out else "failed"
            return ToolResult.failure(f"Couldn't {'connect' if args.connect else 'disconnect'} {d['name']}: {tail} (is it on and nearby?)")
        return ToolResult.success(f"{d['name']} {'connected' if args.connect else 'disconnected'}")


class BluetoothPower(Tool):
    name = "bluetooth_power"
    description = "Turn Bluetooth on or off."
    category = "system"
    risk = RiskLevel.REVERSIBLE

    class Args(ToolArgs):
        on: bool

    def available(self, services):
        return _have("bluetoothctl")

    async def run(self, args, ctx):
        ok, out = await _run(["bluetoothctl", "power", "on" if args.on else "off"])
        return ToolResult.success(f"Bluetooth {'on' if args.on else 'off'}") if ok else ToolResult.failure(out)


# ── Wi-Fi ────────────────────────────────────────────────────────────────
class WifiNetworks(Tool):
    name = "wifi_networks"
    description = "Wi-Fi networks in range (signal, saved or not) and which one you're on."
    category = "system"
    timeout = 25.0

    def available(self, services):
        return _have("nmcli")

    async def run(self, args, ctx):
        ok, out = await _run(["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "dev", "wifi", "list", "--rescan", "auto"], timeout=20)
        if not ok:
            return ToolResult.failure(out or "nmcli failed")
        _, saved = await _run(["nmcli", "-t", "-f", "NAME,TYPE", "con", "show"])
        known = {line.split(":")[0] for line in saved.splitlines() if "wireless" in line}
        nets, seen = [], set()
        for line in out.splitlines():
            parts = re.split(r"(?<!\\):", line)
            if len(parts) < 4 or not parts[1] or parts[1] in seen:
                continue
            seen.add(parts[1])
            nets.append({"ssid": parts[1].replace("\\:", ":"), "signal": int(parts[2] or 0), "current": parts[0] == "*",
                         "saved": parts[1] in known, "secured": bool(parts[3])})
        current = next((n["ssid"] for n in nets if n["current"]), None)
        return ToolResult.success(f"{len(nets)} networks; connected to {current or 'nothing'}", {"networks": nets[:15]})


class WifiConnect(Tool):
    name = "wifi_connect"
    description = "Switch to a SAVED Wi-Fi network, or turn Wi-Fi on/off. New networks need their password typed by the user."
    category = "system"
    risk = RiskLevel.SENSITIVE  # changes the network you're on
    timeout = 40.0

    class Args(ToolArgs):
        ssid: str | None = Field(None, description="Saved network name")
        radio: Literal["on", "off"] | None = None

    def available(self, services):
        return _have("nmcli")

    def describe(self, args):
        return f"turn Wi-Fi {args.radio}" if args.radio else f"switch Wi-Fi to {args.ssid}"

    async def run(self, args, ctx):
        if args.radio:
            ok, out = await _run(["nmcli", "radio", "wifi", args.radio])
            return ToolResult.success(f"Wi-Fi {args.radio}") if ok else ToolResult.failure(out)
        if not args.ssid:
            return ToolResult.failure("Which network?")
        ok, out = await _run(["nmcli", "con", "up", "id", args.ssid], timeout=35)
        if not ok:
            return ToolResult.failure(f"Couldn't join {args.ssid}: {out.splitlines()[-1] if out else 'failed'} (only saved networks work)")
        return ToolResult.success(f"Connected to {args.ssid}")


# ── power ────────────────────────────────────────────────────────────────
LOCKERS = ("hyprlock", "swaylock", "gtklock")


class LockScreen(Tool):
    name = "lock_screen"
    description = "Lock the screen."
    category = "system"
    risk = RiskLevel.REVERSIBLE

    def available(self, services):
        from nexus.platform import IS_MAC

        if IS_MAC or any(shutil.which(l) for l in LOCKERS) or shutil.which("loginctl"):
            return True, ""
        return False, f"no screen locker installed ({', '.join(LOCKERS)})"

    async def run(self, args, ctx):
        from nexus.platform import IS_MAC

        if IS_MAC:  # the system's Lock Screen shortcut (⌃⌘Q)
            r = await process.run(["osascript", "-e", 'tell application "System Events" to keystroke "q" using {control down, command down}'], timeout=10)
            return ToolResult.success("Screen locked") if r.ok else ToolResult.failure("Couldn't lock: allow Accessibility for NEXUS")
        locker = next((l for l in LOCKERS if shutil.which(l)), None)
        if locker is None:  # KDE, GNOME…: the session's own lock screen
            r = await process.run(["loginctl", "lock-session"], timeout=10)
            return ToolResult.success("Screen locked") if r.ok else ToolResult.failure(f"Couldn't lock: {r.stderr[-200:]}")
        argv = [locker]
        if locker == "hyprlock" and not (Path.home() / ".config/hypr/hyprlock.conf").is_file() \
                and Path("/usr/share/hypr/hyprlock.conf").is_file():
            argv += ["--config", "/usr/share/hypr/hyprlock.conf"]  # no user config: the packaged default, not a blank screen
        process.spawn_detached(argv)
        return ToolResult.success("Screen locked")


# ── boot menu + login screen (Nimbus, from the hyprland-ecosystem repo) ──
NIMBUS_SYNC = Path.home() / ".local/share/nimbus-boot/sync.sh"


class SyncBootTheme(Tool):
    name = "sync_boot_theme"
    description = ("Re-colour the GRUB boot menu and the SDDM login screen to match the current wallpaper. "
                   "Opens a terminal where the user types their sudo password.")
    category = "system"
    risk = RiskLevel.REVERSIBLE

    def available(self, services):
        if not NIMBUS_SYNC.is_file():
            return False, "the Nimbus boot theme isn't installed (~/.local/share/nimbus-boot)"
        if not shutil.which("kitty"):
            return False, "needs the kitty terminal"
        return True, ""

    def describe(self, args):
        return "sync the boot menu and login screen to your wallpaper"

    async def run(self, args, ctx):
        process.spawn_detached([str(NIMBUS_SYNC)])
        return ToolResult.success("Opened a terminal to re-colour the boot menu and login screen; "
                                  "the user types their password there and gets a notification when it's done")


class PowerAction(Tool):
    name = "power_action"
    description = "Suspend, hibernate, reboot or shut down the computer. Always confirmed with the user."
    category = "system"
    risk = RiskLevel.DESTRUCTIVE

    class Args(ToolArgs):
        action: Literal["suspend", "hibernate", "reboot", "poweroff"]

    def assess(self, args, s):
        level = RiskLevel.SENSITIVE if args.action == "suspend" else RiskLevel.DESTRUCTIVE
        return Assessment(level, {"suspend": "suspends the computer", "hibernate": "hibernates the computer (unsaved work is kept)",
                                  "reboot": "reboots the computer — unsaved work is lost",
                                  "poweroff": "shuts the computer down — unsaved work is lost"}[args.action])

    def describe(self, args):
        return {"suspend": "suspend the computer", "hibernate": "hibernate", "reboot": "restart the computer", "poweroff": "shut down"}[args.action]

    async def run(self, args, ctx):
        # Delayed a moment so the reply can be spoken first.
        from nexus.platform import IS_MAC

        cmd = f"systemctl {args.action}"
        if IS_MAC:  # args.action is one of four fixed words (Literal), never model text
            cmd = {"suspend": "pmset sleepnow", "hibernate": "pmset sleepnow",
                   "reboot": "osascript -e 'tell application \"System Events\" to restart'",
                   "poweroff": "osascript -e 'tell application \"System Events\" to shut down'"}[args.action]
        subprocess.Popen(["sh", "-c", f"sleep 4; {cmd}"], start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return ToolResult.success(f"{args.action.capitalize()} in a few seconds")


# ── phone (KDE Connect) ──────────────────────────────────────────────────
async def _phone_id() -> tuple[str | None, str]:
    ok, out = await _run(["kdeconnect-cli", "--list-available", "--id-name-only"], timeout=10)
    if not out.strip():
        # kdeconnectd may have only just been started (D-Bus activation): look for the phone again
        await _run(["kdeconnect-cli", "--refresh"], timeout=10)
        await asyncio.sleep(4)
        ok, out = await _run(["kdeconnect-cli", "--list-available", "--id-name-only"], timeout=10)
    # with nothing paired, kdeconnect-cli prints "0 devices found" (to stderr, which _run falls back to)
    line = next((l for l in out.splitlines() if l.strip() and not re.match(r"\d+ devices? found", l.strip())), "")
    if not ok or not line:
        return None, "Your phone isn't reachable over KDE Connect (same Wi-Fi, app open, paired?)"
    dev_id, _, name = line.partition(" ")
    return dev_id, name


class PhoneAction(Tool):
    name = "phone"
    sends_out = True
    description = ("Your phone via KDE Connect: 'ring' it to find it, 'ping' it, send it a link or file ('share'), "
                   "a piece of text ('share_text') or this computer's clipboard ('clipboard', for 'send this to my phone'), "
                   "or send a text message ('sms', always confirmed).")
    category = "system"
    risk = RiskLevel.REVERSIBLE
    timeout = 20.0

    class Args(ToolArgs):
        action: Literal["ring", "ping", "share", "share_text", "clipboard", "sms"]
        text: str | None = Field(None, max_length=1000, description="Link/file path to share, text for share_text (lands on the phone's clipboard), or the SMS text")
        to: str | None = Field(None, description="Phone number for an SMS")

    def available(self, services):
        return _have("kdeconnect-cli")

    def assess(self, args, s):
        if args.action == "sms":
            return Assessment(RiskLevel.DESTRUCTIVE, f"sends a text to {args.to}: “{(args.text or '')[:80]}”")
        if args.action in ("share", "share_text", "clipboard"):
            from nexus.security.secrets import contains_secret

            if args.action == "share_text" and contains_secret(args.text or ""):
                raise PermissionDenied("that looks like a password or key; NEXUS won't send secrets")
            return Assessment(RiskLevel.SENSITIVE, "sends " + ("your clipboard" if args.action == "clipboard" else "something") + " to your phone")
        return Assessment(RiskLevel.REVERSIBLE, args.action)

    async def run(self, args, ctx):
        dev, name = await _phone_id()
        if not dev:
            return ToolResult.failure(name)
        base = ["kdeconnect-cli", "-d", dev]
        if args.action == "ring":
            ok, out = await _run([*base, "--ring"])
        elif args.action == "ping":
            ok, out = await _run([*base, "--ping-msg", args.text or "Ping from NEXUS"])
        elif args.action == "share":
            if not args.text:
                return ToolResult.failure("Share what?")
            target = args.text
            if not re.match(r"https?://", target):
                path = ctx.services.policy.guard.resolve(target)
                if ctx.services.policy.guard.is_sensitive(path) or not path.exists():
                    return ToolResult.failure(f"Can't share {path}")
                target = str(path)
            ok, out = await _run([*base, "--share", target], timeout=60)
        elif args.action == "share_text":
            if not args.text:
                return ToolResult.failure("Send what?")
            ok, out = await _run([*base, "--share-text", args.text])
        elif args.action == "clipboard":
            from nexus.security.secrets import contains_secret

            clip = await process.run(["wl-paste", "--no-newline"], timeout=5) if shutil.which("wl-paste") else None
            if clip is not None and clip.ok and contains_secret(clip.stdout):
                return ToolResult.failure("Your clipboard looks like it holds a password or key, so NEXUS won't send it.")
            ok, out = await _run([*base, "--send-clipboard"])
        else:
            if not (args.to and args.text):
                return ToolResult.failure("A text needs a number and a message")
            ok, out = await _run([*base, "--send-sms", args.text, "--destination", args.to])
        return ToolResult.success(f"{args.action} sent to {name}") if ok else ToolResult.failure(out or "kdeconnect-cli failed")


# ── Home Assistant ───────────────────────────────────────────────────────
def _hass(services) -> tuple[str, str] | None:
    c = services.config.companion
    if not c.home_assistant_url:
        return None
    token = os.environ.get("NEXUS_HASS_TOKEN", "")
    path = Path(c.home_assistant_token_file).expanduser()
    if not token and path.is_file():
        path.chmod(0o600)
        token = path.read_text().strip()
    return (c.home_assistant_url.rstrip("/"), token) if token else None


class SmartHome(Tool):
    name = "smart_home"
    description = ("Home Assistant: 'list' devices (optionally filtered, e.g. 'light'), or turn_on / turn_off / toggle one "
                   "by name, e.g. 'bedroom lamp'.")
    category = "system"
    risk = RiskLevel.REVERSIBLE
    timeout = 20.0

    class Args(ToolArgs):
        action: Literal["list", "turn_on", "turn_off", "toggle"] = "list"
        name: str | None = Field(None, description="Device name or entity id, or a filter for list")

    def available(self, services):
        return (True, "") if _hass(services) else (False, "Home Assistant not set up (companion.home_assistant_url + token)")

    def assess(self, args, s):
        if args.action == "list":
            return Assessment(RiskLevel.READ_ONLY, "lists devices")
        if args.name and args.name.split(".")[0] in ("lock", "alarm_control_panel", "cover"):
            return Assessment(RiskLevel.DESTRUCTIVE, f"{args.action} {args.name} (security device)")
        return Assessment(RiskLevel.REVERSIBLE, f"{args.action} {args.name}")

    async def run(self, args, ctx):
        url, token = _hass(ctx.services)  # type: ignore[misc]
        headers = {"Authorization": f"Bearer {token}"}
        try:
            async with httpx.AsyncClient(timeout=10, headers=headers) as c:
                r = await c.get(f"{url}/api/states")
                r.raise_for_status()
                states = r.json()
                ents = [{"id": e["entity_id"], "name": e["attributes"].get("friendly_name", e["entity_id"]), "state": e["state"]}
                        for e in states if e["entity_id"].split(".")[0] in
                        ("light", "switch", "fan", "climate", "media_player", "cover", "lock", "scene", "script", "sensor")]
                f = (args.name or "").casefold()
                if args.action == "list":
                    hits = [e for e in ents if f in e["id"].casefold() or f in e["name"].casefold()] if f else ents
                    return ToolResult.success(f"{len(hits)} device(s)", {"devices": hits[:40]})
                hit = next((e for e in ents if f in (e["id"].casefold(), e["name"].casefold())), None) or \
                    next((e for e in ents if f and f in e["name"].casefold()), None)
                if not hit:
                    return ToolResult.failure(f"No device called {args.name!r}")
                domain = hit["id"].split(".")[0]
                svc = "turn_on" if domain in ("scene", "script") and args.action != "turn_off" else args.action
                r = await c.post(f"{url}/api/services/{'homeassistant' if domain not in ('scene', 'script') else domain}/{svc}",
                                 json={"entity_id": hit["id"]})
                r.raise_for_status()
        except httpx.HTTPError as exc:
            return ToolResult.failure(f"Home Assistant: {exc.__class__.__name__}")
        return ToolResult.success(f"{hit['name']}: {args.action.replace('_', ' ')}")


class CallMicrophone(Tool):
    name = "call_microphone"
    description = ("Let NEXUS talk in a call: 'on' creates a virtual microphone, 'NEXUS Mic (you + NEXUS)', that carries "
                   "the user's voice plus NEXUS's; they pick it as the microphone in Discord/Zoom/Meet. 'off' removes it. "
                   "For 'join my call', 'speak in my discord call', 'stop talking in the call'.")
    category = "system"
    risk = RiskLevel.REVERSIBLE

    class Args(ToolArgs):
        action: Literal["on", "off", "status"] = "on"

    def available(self, s):
        from nexus.voice.call_mic import CallMic

        return CallMic.available()

    def assess(self, args, s):
        if args.action == "on":
            return Assessment(RiskLevel.SENSITIVE, "adds a temporary virtual microphone (removed when turned off or NEXUS quits)")
        return Assessment(RiskLevel.REVERSIBLE, "call microphone " + args.action)

    async def run(self, args, ctx):
        from nexus.voice.call_mic import MIC_NAME, CallMic

        s = ctx.services
        mic: CallMic | None = s.extras.get("call_mic")
        voice = s.extras.get("voice")
        if args.action == "status":
            return ToolResult.success(f"on: pick '{MIC_NAME}' as your microphone" if mic and mic.on else "off")
        if args.action == "off":
            if mic:
                await asyncio.to_thread(mic.stop)
                s.extras.pop("call_mic", None)
            if voice is not None:
                voice.player.mirror = None
            return ToolResult.success("Call microphone removed")
        mic = mic or CallMic()
        try:
            await asyncio.to_thread(mic.start)
        except Exception as exc:
            return ToolResult.failure(f"couldn't create the call microphone: {exc}")
        s.extras["call_mic"] = mic
        if voice is not None:
            voice.player.mirror = mic.feed
        note = "" if voice is not None else " (voice is off, so I have nothing to say into it yet)"
        return ToolResult.success(f"Ready: choose '{MIC_NAME}' as the microphone in your call app{note}")


class WhatsAppBotControl(Tool):
    name = "whatsapp_bot"
    description = ("The WhatsApp bot that lets the user chat with NEXUS from their phone: 'on' (opens a temporary "
                   "Cloudflare tunnel for Meta's webhook; asks first), 'off', or 'status' (also what's missing in setup).")
    category = "system"
    risk = RiskLevel.REVERSIBLE
    timeout = 90.0

    class Args(ToolArgs):
        action: Literal["on", "off", "status"] = "status"

    def assess(self, args, s):
        if args.action == "on":
            return Assessment(RiskLevel.SENSITIVE, "opens a public HTTPS tunnel to NEXUS's WhatsApp webhook while the bot is on "
                                                   "(only your number is answered; every message is signature-checked)")
        return Assessment(RiskLevel.READ_ONLY, "WhatsApp bot " + args.action)

    async def run(self, args, ctx):
        from nexus.channels.whatsapp import WhatsAppBot

        s = ctx.services
        bot = s.extras.get("whatsapp")
        if args.action == "status":
            if bot:
                return ToolResult.success(f"WhatsApp bot {bot.status}")
            missing = WhatsAppBot.missing()
            cfg = s.config.whatsapp
            if not cfg.owner_number:
                missing.insert(0, "whatsapp.owner_number")
            if not cfg.phone_number_id:
                missing.insert(1, "whatsapp.phone_number_id")
            return ToolResult.success("WhatsApp bot off" + (". Setup still needs: " + "; ".join(missing) + " (see docs/WHATSAPP.md)" if missing else ""))
        if args.action == "off":
            if bot:
                await s.extras.pop("whatsapp").stop()
            return ToolResult.success("WhatsApp bot off; the tunnel is closed")
        if bot:
            return ToolResult.success(f"WhatsApp bot already {bot.status}")
        orch = s.extras.get("orchestrator")
        if orch is None:
            return ToolResult.failure("NEXUS's request handler isn't reachable from here")
        bot = WhatsAppBot(s, orch)
        try:
            note = await bot.start()
        except Exception as exc:
            await bot.stop()
            return ToolResult.failure(str(exc))
        s.extras["whatsapp"] = bot
        return ToolResult.success(f"WhatsApp bot on: message NEXUS's WhatsApp number from your phone. {note}")
