"""The NEXUS phone app server (docs/PHONE.md).

Serves the Home Screen web app in ``nexus/remote/web`` and one WebSocket, ``/ws``, that
speaks the shell protocol (relayed to the shell socket) plus a few phone-only messages:
voice from the phone's microphone, file uploads into the Memory library, Away mode and
the laptop's battery.

Locked down, because this is the one part of NEXUS meant to be reached from another device:
  * it listens on 127.0.0.1 (``tailscale serve`` publishes it over HTTPS inside your tailnet
    only), or on one LAN address you name, with NEXUS's own certificate;
  * every connection must pair first (a one-time code shown on the laptop) and then show its
    own device token; only token hashes are stored, and repeated failures lock pairing;
  * Host and Origin must match, so other web pages can't drive it (DNS rebinding, CSRF);
  * the phone gets a fixed list of commands, never the panel, the screen or the config;
  * approvals from the phone can be switched off per device, and each one is audited;
  * strict Content-Security-Policy on the app itself; nothing is loaded from the internet.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import mimetypes
import os
import re
import shutil
import ssl
import subprocess
import time
from pathlib import Path
from typing import Any

import numpy as np

from nexus.remote.devices import Device, DeviceStore

log = logging.getLogger("nexus.remote")

WEB_DIR = Path(__file__).with_name("web")
AUTH_TIMEOUT = 10.0
MAX_UPLOAD = 60 << 20     # one file from the phone
MAX_AUDIO_SECONDS = 120
SAMPLE_RATE = 16000
STATUS_EVERY = 20.0

# shell commands a phone may send; everything else is dropped
PHONE_COMMANDS = {"hello", "submit", "cancel", "approve", "agent", "library", "memories", "new", "mode", "models", "model"}
# library actions that would use the laptop's own files or dialogs
LAPTOP_ONLY_LIBRARY = {"add", "pick"}
# daemon messages the phone doesn't need (mic levels arrive many times a second)
DROP_TO_PHONE = {"level", "point", "panel", "island"}

CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
       "media-src 'self' blob: data:; connect-src 'self'; manifest-src 'self'; worker-src 'self'; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")


def devices_path(data_dir: Path) -> Path:
    return Path(data_dir) / "remote" / "devices.json"


MAC_TAILSCALE = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"


def tailscale_exe() -> str | None:
    """The tailscale CLI (on macOS it lives inside the app unless the CLI was installed)."""
    exe = shutil.which("tailscale")
    if exe:
        return exe
    return MAC_TAILSCALE if os.access(MAC_TAILSCALE, os.X_OK) else None


def tailscale_name() -> str:
    """This machine's MagicDNS name (laptop.tail1234.ts.net), or ''."""
    exe = tailscale_exe()
    if not exe:
        return ""
    try:
        out = subprocess.run([exe, "status", "--json", "--self", "--peers=false"], capture_output=True, text=True, timeout=5)
        return str(json.loads(out.stdout).get("Self", {}).get("DNSName", "")).rstrip(".")
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""


def palette() -> dict[str, str]:
    """The shell's wallpaper colours (palette.py's cache), so the phone matches the desktop."""
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "nexus" / "palette.json"
    try:
        v = json.loads(cache.read_text()).get("value", {})
    except (OSError, ValueError, AttributeError):
        return {}
    if not v.get("ok"):
        return {}
    return {k: v[k] for k in ("accent", "accent2", "accent3") if re.fullmatch(r"#[0-9a-fA-F]{6}", str(v.get(k, "")))}


class _Upload:
    def __init__(self, name: str, size: int, folder: Path) -> None:
        safe = re.sub(r"[^\w.\- ()]+", "_", Path(name).name).strip(" .") or "upload"
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = folder / f"{int(time.time())}-{safe[:80]}"
        self.size = size
        self.got = 0
        self.fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)

    def write(self, chunk: bytes) -> bool:
        self.got += len(chunk)
        if self.got > min(self.size, MAX_UPLOAD):
            return False
        os.write(self.fd, chunk)
        return True

    def close(self) -> None:
        try:
            os.close(self.fd)
        except OSError:
            pass


class PhoneSession:
    """One connected phone."""

    def __init__(self, server: "RemoteServer", ws: Any, device: Device) -> None:
        self.server = server
        self.ws = ws
        self.device = device
        self.reader: asyncio.StreamReader | None = None
        self.writer: asyncio.StreamWriter | None = None
        self.audio: bytearray | None = None
        self.upload: _Upload | None = None
        self.voice_turn = False  # the last request was spoken: speak the reply back

    async def send(self, msg: dict[str, Any]) -> None:
        try:
            await self.ws.send(json.dumps(msg, ensure_ascii=False))
        except Exception:
            pass

    async def run(self) -> None:
        from nexus.ui.shell_server import socket_path

        try:
            self.reader, self.writer = await asyncio.open_unix_connection(str(socket_path()), limit=8 << 20)
        except OSError:
            await self.ws.close(1011, "NEXUS isn't running")
            return
        self._shell({"cmd": "remote"})  # not the on-screen shell: don't count as it
        await self.send({"t": "authed", "device": {"id": self.device.id, "name": self.device.name,
                                                   "canApprove": self.server.can_approve(self.device)},
                         "theme": palette(), "name": self.server.rt.services.config.general.assistant_name})
        await self.send(self.server.status())
        tasks = [asyncio.create_task(self._from_phone()), asyncio.create_task(self._from_shell())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
            if self.upload:
                self.upload.close()
                self.upload.path.unlink(missing_ok=True)
            self.writer.close()

    def _shell(self, msg: dict[str, Any]) -> None:
        assert self.writer is not None
        self.writer.write(json.dumps(msg, ensure_ascii=False).replace("\n", " ").encode() + b"\n")

    async def _from_shell(self) -> None:
        assert self.reader is not None
        while line := await self.reader.readline():
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            t = msg.get("t")
            if t in DROP_TO_PHONE:
                continue
            if t == "hello":  # the laptop's view of things, minus what only matters on the laptop
                for k in ("config", "configFile", "health"):
                    msg.pop(k, None)
            await self.send(msg)
            if t == "reply" and self.voice_turn:
                self.voice_turn = False
                asyncio.create_task(self._speak(str(msg.get("text", ""))))

    async def _from_phone(self) -> None:
        async for raw in self.ws:
            if isinstance(raw, bytes):
                await self._binary(raw)
                continue
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(msg, dict):
                continue
            await self._message(msg)

    async def _binary(self, chunk: bytes) -> None:
        if self.audio is not None:
            if len(self.audio) + len(chunk) > MAX_AUDIO_SECONDS * SAMPLE_RATE * 2:
                self.audio = None
                await self.send({"t": "toast", "kind": "warning", "text": "That recording was too long"})
                return
            self.audio += chunk
        elif self.upload is not None:
            if not self.upload.write(chunk):
                self.upload.close()
                self.upload.path.unlink(missing_ok=True)
                self.upload = None
                await self.send({"t": "upload_failed", "text": "That file is too big (60 MB at most)"})

    async def _message(self, msg: dict[str, Any]) -> None:
        t = msg.get("t")
        if t == "audio_start":
            self.audio = bytearray()
        elif t == "audio_end" and self.audio is not None:
            pcm, self.audio = bytes(self.audio), None
            asyncio.create_task(self._transcribe(pcm))
        elif t == "audio_cancel":
            self.audio = None
        elif t == "upload":
            try:
                self.upload = _Upload(str(msg.get("name", "upload")), int(msg.get("size", 0)), self.server.inbox)
            except (OSError, ValueError) as exc:
                await self.send({"t": "upload_failed", "text": f"Couldn't save it: {exc}"})
        elif t == "upload_end" and self.upload is not None:
            up, self.upload = self.upload, None
            up.close()
            asyncio.create_task(self._add_upload(up, str(msg.get("title", ""))))
        elif t == "away":
            await self.server.set_away(bool(msg.get("on")), by=self.device.name)
        elif t == "status":
            await self.send(self.server.status())
        elif "cmd" in msg:
            await self._command(msg)

    async def _command(self, msg: dict[str, Any]) -> None:
        cmd = str(msg.get("cmd", ""))
        if cmd not in PHONE_COMMANDS:
            log.info("Phone %s sent a command phones can't use: %s", self.device.name, cmd[:30])
            return
        if cmd == "library" and str(msg.get("action", "")) in LAPTOP_ONLY_LIBRARY:
            return
        if cmd == "approve":
            ok = self.server.can_approve(self.device)
            self.server.rt.services.audit.record(event="remote_approval", device=self.device.name, device_id=self.device.id,
                                                 approval=str(msg.get("id", ""))[:64], approved=bool(msg.get("approved")),
                                                 accepted=ok)
            if not ok:
                await self.send({"t": "toast", "kind": "warning", "text": "Approvals from this phone are off. Answer on the laptop."})
                return
        if cmd == "submit":
            msg = {"cmd": "submit", "text": str(msg.get("text", ""))[:4000]}
        self._shell(msg)

    async def _transcribe(self, pcm: bytes) -> None:
        stt = self.server.rt.services.stt
        if stt is None or not stt.available:
            await self.send({"t": "toast", "kind": "error", "text": "Speech recognition isn't set up on the laptop"})
            return
        audio = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16)
        if audio.size < SAMPLE_RATE * 0.3:
            await self.send({"t": "heard", "text": "", "final": True})
            return
        await self.send({"t": "transcribing"})
        try:
            text = await stt.transcribe(audio, SAMPLE_RATE)
        except Exception as exc:
            log.warning("Phone transcription failed: %s", exc)
            await self.send({"t": "toast", "kind": "error", "text": "Couldn't understand that recording"})
            return
        await self.send({"t": "heard", "text": text, "final": True})
        if text.strip():
            self.voice_turn = self.server.rt.services.config.remote.speak_replies
            self._shell({"cmd": "submit", "text": text.strip()[:4000]})

    async def _speak(self, text: str) -> None:
        wav = await self.server.speak(text)
        if wav:
            await self.send({"t": "audio", "mime": "audio/wav", "data": base64.b64encode(wav).decode()})

    async def _add_upload(self, up: _Upload, title: str) -> None:
        lib = self.server.rt.services.extras.get("library")
        if lib is None:
            up.path.unlink(missing_ok=True)
            await self.send({"t": "upload_failed", "text": "The Memory library isn't running"})
            return
        try:
            item = await lib.add_file(up.path, title=title.strip()[:200])
        except Exception as exc:
            await self.send({"t": "upload_failed", "text": str(exc)})
            return
        finally:
            up.path.unlink(missing_ok=True)  # the library keeps its own copy
        await self.send({"t": "uploaded", "title": item.title, "id": item.id})
        self._shell({"cmd": "library", "action": "list"})


class RemoteServer:
    def __init__(self, runtime: Any) -> None:
        self.rt = runtime
        s = runtime.services
        self.cfg = s.config.remote
        self.devices = DeviceStore(devices_path(s.config.paths.data_dir))
        self.inbox = Path(s.config.paths.data_dir) / "remote" / "inbox"
        self.sessions: set[PhoneSession] = set()
        self._server: Any = None
        self._status_task: asyncio.Task | None = None
        self._tts: Any = None
        self.host = ""   # what the phone connects to (shown with the QR code)
        self.port = self.cfg.port

    # ── lifecycle ────────────────────────────────────────────────────────
    async def start(self) -> bool:
        try:
            from websockets.asyncio.server import serve
        except ImportError:
            log.warning("The phone app needs the 'websockets' package")
            return False
        address, tls = "127.0.0.1", None
        if self.cfg.listen == "lan":
            if not self.cfg.lan_address:
                log.warning("remote.listen = \"lan\" needs remote.lan_address; the phone app is off")
                return False
            from nexus.remote import certs

            address = self.cfg.lan_address
            cert, key = certs.ensure(Path(self.rt.services.config.paths.data_dir) / "remote" / "tls", address)
            tls = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
            tls.load_cert_chain(cert, key)
        try:
            self._server = await serve(self._handle, address, self.cfg.port, ssl=tls, max_size=2 << 20,
                                       process_request=self._http, server_header="NEXUS")
        except OSError as exc:
            log.warning("Phone app couldn't listen on %s:%s: %s", address, self.cfg.port, exc)
            return False
        self.host = (self.cfg.lan_address if self.cfg.listen == "lan" else await asyncio.to_thread(tailscale_name))
        self._status_task = asyncio.create_task(self._status_loop())
        self.rt.services.extras["remote"] = self
        log.info("Phone app on %s:%d (%s)", address, self.cfg.port, self.cfg.listen)
        return True

    async def stop(self) -> None:
        if self._status_task:
            self._status_task.cancel()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
        self.rt.services.extras.pop("remote", None)

    # ── addresses and pairing ────────────────────────────────────────────
    def url(self) -> str:
        if self.cfg.listen == "lan":
            return f"https://{self.cfg.lan_address}:{self.cfg.port}/"
        if self.host:
            return f"https://{self.host}/"
        return f"http://127.0.0.1:{self.cfg.port}/"

    def pair_info(self) -> dict[str, Any]:
        code = self.devices.new_code()
        link = f"{self.url()}#pair={code}"
        return {"url": self.url(), "link": link, "code": code, "seconds": self.devices.code_valid_for(),
                "tailscale": bool(self.host) or self.cfg.listen == "lan", "qr": _qr_png(link)}

    def can_approve(self, device: Device) -> bool:
        return self.cfg.allow_approvals and device.can_approve

    def _allowed_host(self, host: str) -> bool:
        host = host.strip().lower()
        name = host.rsplit(":", 1)[0] if not host.startswith("[") else host
        if self.cfg.listen == "lan":
            return name == self.cfg.lan_address.lower()
        return name in ("127.0.0.1", "localhost") or (bool(self.host) and name == self.host.lower()) or name.endswith(".ts.net")

    # ── HTTP: the app's files ────────────────────────────────────────────
    def _http(self, connection: Any, request: Any) -> Any:
        from websockets.datastructures import Headers
        from websockets.http11 import Response

        host = request.headers.get("Host", "")
        if not self._allowed_host(host):
            return connection.respond(421, "Misdirected request\n")
        path = request.path.split("?", 1)[0]
        if path == "/ws":
            origin = request.headers.get("Origin", "")
            if origin and origin.lower().split("://", 1)[-1] != host.lower():
                log.warning("Refused a phone connection from another site (%s)", origin[:80])
                return connection.respond(403, "Forbidden\n")
            connection.nexus_cookie_token = _cookie(request.headers.get("Cookie", ""), COOKIE)
            return None
        if path == "/remember":
            # The app hands over its token in a header (never the URL) and gets it back as a long-lived
            # HttpOnly cookie, so the phone stays paired even if iOS clears the app's local storage.
            # A custom header can't be sent by another site without CORS, which this server never allows.
            token = request.headers.get("X-Nexus-Token", "")
            known = self.devices.known(token)
            resp = connection.respond(204 if known else 401, "")
            resp.headers["Set-Cookie"] = _set_cookie(token if known else "")
            resp.headers["Cache-Control"] = "no-store"
            return resp
        if path == "/forget":
            resp = connection.respond(204, "")
            resp.headers["Set-Cookie"] = _set_cookie("")
            resp.headers["Cache-Control"] = "no-store"
            return resp
        if path == "/nexus-ca.crt" and self.cfg.listen == "lan":
            from nexus.remote import certs

            body = certs.ca_path(Path(self.rt.services.config.paths.data_dir) / "remote" / "tls").read_bytes()
            mime = "application/x-x509-ca-cert"
        else:
            name = "index.html" if path in ("/", "/index.html") else path.lstrip("/")
            target = (WEB_DIR / name).resolve()
            if not name or WEB_DIR.resolve() not in target.parents or not target.is_file():
                return connection.respond(404, "Not found\n")
            body = target.read_bytes()
            mime = {".webmanifest": "application/manifest+json", ".js": "text/javascript"}.get(
                target.suffix, mimetypes.guess_type(target.name)[0] or "application/octet-stream")
        headers = Headers([
            ("Content-Type", mime + ("; charset=utf-8" if mime.startswith(("text/", "application/manifest")) else "")),
            ("Content-Length", str(len(body))), ("Content-Security-Policy", CSP),
            ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
            ("Cache-Control", "no-cache"), ("Permissions-Policy", "microphone=(self), camera=(self), geolocation=()"),
        ])
        return Response(200, "OK", headers, body)

    # ── WebSocket ────────────────────────────────────────────────────────
    async def _handle(self, ws: Any) -> None:
        try:
            first = json.loads(await asyncio.wait_for(ws.recv(), AUTH_TIMEOUT))
        except Exception:
            await ws.close(4000, "expected pair or auth")
            return
        if not isinstance(first, dict):
            await ws.close(4000, "expected pair or auth")
            return
        device: Device | None = None
        if first.get("t") == "pair":
            got = self.devices.pair(str(first.get("code", "")), str(first.get("name", "Phone")))
            if got is None:
                await ws.send(json.dumps({"t": "pair_failed", "text": "That code didn't work. Make a new one on the laptop."}))
                await ws.close(4001, "bad code")
                return
            device, token = got
            self.rt.services.audit.record(event="remote_paired", device=device.name, device_id=device.id)
            await self._toast(f"Paired “{device.name}” with NEXUS")
            await ws.send(json.dumps({"t": "paired", "token": token, "device": {"id": device.id, "name": device.name}}))
        elif first.get("t") == "auth":
            token = str(first.get("token") or "") or getattr(ws, "nexus_cookie_token", "")
            device = self.devices.authenticate(token)
            if device is None:
                await ws.send(json.dumps({"t": "auth_failed"}))
                await ws.close(4001, "bad token")
                return
        else:
            await ws.close(4000, "expected pair or auth")
            return
        session = PhoneSession(self, ws, device)
        self.sessions.add(session)
        try:
            await session.run()
        finally:
            self.sessions.discard(session)

    async def broadcast(self, msg: dict[str, Any]) -> None:
        for sess in list(self.sessions):
            await sess.send(msg)

    def disconnect(self, device_id: str) -> None:
        for sess in list(self.sessions):
            if sess.device.id == device_id:
                asyncio.create_task(sess.ws.close(4003, "unpaired"))

    async def _toast(self, text: str) -> None:
        from nexus.core.events import Event, EventType

        try:
            await self.rt.services.bus.publish(Event("ui.toast", {"kind": "info", "text": text}))
        except Exception:
            pass

    # ── status, Away mode and voice ──────────────────────────────────────
    def status(self) -> dict[str, Any]:
        from nexus.companion import away

        mode = self.rt.services.extras.get("away")
        return {"t": "sys", "power": away.power_status(), "away": mode.info() if mode else {"on": False}}

    async def _status_loop(self) -> None:
        while True:
            await asyncio.sleep(STATUS_EVERY)
            if self.sessions:
                await self.broadcast(self.status())

    async def set_away(self, on: bool, by: str = "") -> None:
        mode = self.rt.services.extras.get("away")
        if mode is None:
            return
        await (mode.enter(by=by) if on else mode.leave(by=by))
        await self.broadcast(self.status())

    async def speak(self, text: str) -> bytes:
        """NEXUS's voice for a reply, as WAV bytes ('' if speech output isn't available)."""
        from nexus.voice.stt import to_wav_bytes

        text = text.strip()
        if not text:
            return b""
        voice = getattr(self.rt, "voice", None)
        tts = voice.tts if voice is not None and getattr(voice, "tts_ok", False) else None
        try:
            if tts is None:
                if self._tts is None:
                    from nexus.voice.tts import load_resilient, make_tts

                    self._tts = await load_resilient(make_tts(self.rt.services.config.voice.tts))
                tts = self._tts
            audio = await tts.synthesize(text[:1500])
            return to_wav_bytes(np.asarray(audio), int(tts.sample_rate))
        except Exception as exc:
            log.info("No voice for the phone: %s", exc)
            return b""


COOKIE = "nexus_device"
COOKIE_MAX_AGE = 400 * 86400  # the longest browsers keep a cookie; each app start renews it


def _cookie(header: str, name: str) -> str:
    for part in header.split(";"):
        key, _, value = part.strip().partition("=")
        if key == name:
            return value.strip()
    return ""


def _set_cookie(token: str) -> str:
    age = COOKIE_MAX_AGE if token else 0
    return f"{COOKIE}={token}; Max-Age={age}; Path=/; Secure; HttpOnly; SameSite=Strict"


def _qr_png(text: str) -> str:
    """The pairing link as a QR code (data: URL), using qrencode when it's installed."""
    exe = shutil.which("qrencode")
    if not exe:
        return ""
    try:
        out = subprocess.run([exe, "-t", "PNG", "-s", "8", "-m", "2", "-o", "-", text], capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return ""
    return "data:image/png;base64," + base64.b64encode(out.stdout).decode() if out.returncode == 0 else ""
