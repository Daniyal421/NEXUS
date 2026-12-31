"""WhatsApp bot: chat with NEXUS from your phone, through Meta's official WhatsApp Business Cloud API.

How it fits together (all of it only while the bot is on):

    your phone ──WhatsApp──▶ Meta ──HTTPS webhook──▶ Cloudflare quick tunnel ──▶ 127.0.0.1:<port> (this file)
    NEXUS's reply ──────────────────────────────────▶ graph.facebook.com /messages ──▶ your phone

- Only messages from ``whatsapp.owner_number`` are answered; everyone else is ignored (and logged).
- Every webhook POST must carry Meta's ``X-Hub-Signature-256`` HMAC of the body, keyed with your
  app secret; anything else is refused before it is even parsed.
- The local server listens on 127.0.0.1 only. The tunnel (``cloudflared tunnel --url``) gets a new
  random https address each start, and NEXUS points the app's webhook at it through the Graph API,
  so there is nothing to paste in Meta's dashboard after the first setup.
- Risky actions still need your OK on the PC (the approval card / "yes"); WhatsApp can't approve.
- Voice notes are transcribed locally with Whisper.
- Secrets (access token, app secret) come from the keyring or ~/.config/nexus/secrets/, never the config.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import re
import secrets
import shutil
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlparse

import httpx

from nexus.core.events import Event
from nexus.security import keys
from nexus.security.secrets import contains_secret

if TYPE_CHECKING:
    from nexus.app.services import Services

log = logging.getLogger("nexus.whatsapp")
GRAPH = "https://graph.facebook.com/v21.0"
MAX_BODY = 2_000_000
TUNNEL_URL = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


def digits(number: str) -> str:
    return re.sub(r"\D", "", number or "")


def valid_signature(app_secret: str, body: bytes, header: str) -> bool:
    if not app_secret or not header.startswith("sha256="):
        return False
    want = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(want, header[7:])


def incoming_messages(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Meta's webhook payload → [{id, from, type, text | media_id}]."""
    out = []
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            for m in value.get("messages") or []:
                item = {"id": m.get("id", ""), "from": digits(m.get("from", "")), "type": m.get("type", "")}
                if item["type"] == "text":
                    item["text"] = (m.get("text") or {}).get("body", "")
                elif item["type"] in ("audio", "voice"):
                    item["media_id"] = (m.get("audio") or m.get("voice") or {}).get("id", "")
                elif item["type"] == "button":
                    item["type"], item["text"] = "text", (m.get("button") or {}).get("text", "")
                out.append(item)
    return out


def split_reply(text: str, limit: int = 3800) -> list[str]:
    """WhatsApp caps a text message at 4096 characters."""
    parts, text = [], text.strip()
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        cut = cut if cut > limit // 2 else text.rfind(" ", 0, limit)
        cut = cut if cut > 0 else limit
        parts.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    return parts + ([text] if text else [])


class WhatsAppBot:
    def __init__(self, services: "Services", orchestrator) -> None:
        self.s = services
        self.orch = orchestrator
        self.cfg = services.config.whatsapp
        self.server: asyncio.base_events.Server | None = None
        self.tunnel: asyncio.subprocess.Process | None = None
        self.public_url = ""
        self.verify_token = ""
        self._seen: dict[str, float] = {}
        self._queue: asyncio.Queue[dict] = asyncio.Queue(maxsize=20)
        self._worker: asyncio.Task | None = None
        self._http = httpx.AsyncClient(timeout=30)
        self.status = "off"

    # ── secrets ─────────────────────────────────────────────────────────
    @staticmethod
    def missing() -> list[str]:
        need = []
        if not keys.has_key("whatsapp_token"):
            need.append("whatsapp_token (the app's access token)")
        if not keys.has_key("whatsapp_app_secret"):
            need.append("whatsapp_app_secret (App settings → Basic → App secret)")
        return need

    def _verify_token(self) -> str:
        path = keys.key_file("whatsapp_verify")
        try:
            token = path.read_text().strip()
        except OSError:
            token = ""
        if not token:
            token = secrets.token_urlsafe(24)
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            path.write_text(token)
            path.chmod(0o600)
        return token

    # ── lifecycle ───────────────────────────────────────────────────────
    async def start(self) -> str:
        problems = []
        if not digits(self.cfg.owner_number):
            problems.append("whatsapp.owner_number (your own number, with country code)")
        if not self.cfg.phone_number_id:
            problems.append("whatsapp.phone_number_id (from the app's WhatsApp → API Setup page)")
        problems += self.missing()
        if problems:
            raise RuntimeError("WhatsApp isn't set up yet; missing: " + "; ".join(problems))
        self.verify_token = self._verify_token()
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", self.cfg.port, limit=MAX_BODY)
        self._worker = asyncio.create_task(self._work(), name="whatsapp")
        if self.cfg.public_url:
            self.public_url = self.cfg.public_url.rstrip("/")
        else:
            self.public_url = await self._start_tunnel()
        registered = await self._register_webhook()
        self.status = f"on ({self.public_url})"
        await self.s.bus.publish(Event("whatsapp.changed", {"on": True}, source="whatsapp"))
        return registered

    async def _start_tunnel(self) -> str:
        exe = shutil.which("cloudflared")
        if not exe:
            raise RuntimeError("cloudflared isn't installed (sudo pacman -S cloudflared), or set whatsapp.public_url")
        self.tunnel = await asyncio.create_subprocess_exec(
            exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self.cfg.port}",
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        assert self.tunnel.stderr
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            line = await asyncio.wait_for(self.tunnel.stderr.readline(), 40)
            if not line:
                break
            m = TUNNEL_URL.search(line.decode(errors="replace"))
            if m:
                asyncio.create_task(self._drain(self.tunnel.stderr))
                return m.group(0)
        raise RuntimeError("the Cloudflare tunnel didn't come up")

    @staticmethod
    async def _drain(stream: asyncio.StreamReader) -> None:
        while await stream.readline():
            pass

    async def _register_webhook(self) -> str:
        """Point the Meta app's webhook at this run's tunnel address (needs whatsapp.app_id)."""
        if not self.cfg.app_id:
            return (f"Set the webhook in Meta's dashboard to {self.public_url}/webhook with verify token in "
                    f"{keys.key_file('whatsapp_verify')} (or set whatsapp.app_id to do this automatically)")
        secret = keys.read_key("whatsapp_app_secret")
        r = await self._http.post(f"{GRAPH}/{self.cfg.app_id}/subscriptions", data={
            "object": "whatsapp_business_account", "callback_url": f"{self.public_url}/webhook",
            "fields": "messages", "verify_token": self.verify_token,
            "access_token": f"{self.cfg.app_id}|{secret}"})
        if r.status_code != 200:
            raise RuntimeError(f"Meta refused the webhook address: {r.text[:300]}")
        if self.cfg.business_account_id:
            # messages reach the app's webhook only once the WhatsApp account is subscribed to the app
            s = await self._http.post(f"{GRAPH}/{self.cfg.business_account_id}/subscribed_apps",
                                      headers={"Authorization": f"Bearer {keys.read_key('whatsapp_token')}"})
            if s.status_code != 200:
                raise RuntimeError(f"Meta refused to link the WhatsApp account to the app: {s.text[:300]}")
            return "webhook registered, WhatsApp account linked"
        return "webhook registered"

    async def stop(self) -> None:
        if self.tunnel and self.tunnel.returncode is None:
            self.tunnel.terminate()
            try:
                await asyncio.wait_for(self.tunnel.wait(), 5)
            except asyncio.TimeoutError:
                self.tunnel.kill()
        self.tunnel = None
        if self.server:
            self.server.close()
            self.server = None
        if self._worker:
            self._worker.cancel()
        await self._http.aclose()
        self.status = "off"
        await self.s.bus.publish(Event("whatsapp.changed", {"on": False}, source="whatsapp"))

    # ── HTTP ────────────────────────────────────────────────────────────
    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            status, body = await asyncio.wait_for(self._respond(reader), 15)
        except (asyncio.TimeoutError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            status, body = 400, b"bad request"
        except Exception:
            log.exception("WhatsApp webhook failed")
            status, body = 500, b"error"
        reason = {200: "OK", 400: "Bad Request", 403: "Forbidden", 404: "Not Found", 413: "Too Large", 500: "Error"}.get(status, "OK")
        writer.write(f"HTTP/1.1 {status} {reason}\r\nContent-Type: text/plain\r\nContent-Length: {len(body)}\r\n"
                     "Connection: close\r\n\r\n".encode() + body)
        try:
            await writer.drain()
        finally:
            writer.close()

    async def _respond(self, reader: asyncio.StreamReader) -> tuple[int, bytes]:
        head = await reader.readuntil(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        method, target, _ = (lines[0].split(" ") + ["", ""])[:3]
        headers = {k.strip().lower(): v.strip() for k, v in (l.split(":", 1) for l in lines[1:] if ":" in l)}
        url = urlparse(target)
        if url.path.rstrip("/") != "/webhook":
            return 404, b"not found"
        if method == "GET":  # Meta's one-time verification handshake
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            if q.get("hub.mode") == "subscribe" and hmac.compare_digest(q.get("hub.verify_token", ""), self.verify_token):
                return 200, q.get("hub.challenge", "").encode()[:200]
            return 403, b"forbidden"
        if method != "POST":
            return 404, b"not found"
        length = int(headers.get("content-length", "0") or 0)
        if length <= 0 or length > MAX_BODY:
            return 413, b"too large"
        body = await reader.readexactly(length)
        if not valid_signature(keys.read_key("whatsapp_app_secret"), body, headers.get("x-hub-signature-256", "")):
            log.warning("WhatsApp webhook with a bad signature refused")
            return 403, b"bad signature"
        for msg in incoming_messages(json.loads(body)):
            self._accept(msg)
        return 200, b"ok"

    def _accept(self, msg: dict) -> None:
        now = time.time()
        self._seen = {k: t for k, t in self._seen.items() if now - t < 3600}
        if not msg["id"] or msg["id"] in self._seen:
            return  # Meta retries deliveries; answer each message once
        self._seen[msg["id"]] = now
        if msg["from"] != digits(self.cfg.owner_number):
            log.info("WhatsApp message from a number that isn't yours ignored")
            return
        try:
            self._queue.put_nowait(msg)
        except asyncio.QueueFull:
            log.warning("WhatsApp: too many messages waiting; one dropped")

    # ── turning messages into turns ─────────────────────────────────────
    async def _work(self) -> None:
        while True:
            msg = await self._queue.get()
            try:
                await self._answer(msg)
            except Exception as exc:
                log.exception("WhatsApp turn failed")
                await self.send(msg["from"], f"Sorry, that failed on the PC: {str(exc)[:200]}")

    async def _answer(self, msg: dict) -> None:
        text = msg.get("text", "").strip()
        if msg["type"] in ("audio", "voice") and msg.get("media_id"):
            text = await self._transcribe(msg["media_id"])
            if not text:
                await self.send(msg["from"], "I couldn't make out that voice note.")
                return
            await self.send(msg["from"], f"🎙 “{text[:300]}”")
        if not text:
            await self.send(msg["from"], "I can read text and voice notes.")
            return
        await self._read_receipt(msg["id"])
        from nexus.core.events import EventType

        def on_approval(e) -> None:  # WhatsApp can't approve; say where to
            summary = str(e.payload.get("summary") or e.payload.get("tool") or "an action")[:200]
            asyncio.get_running_loop().create_task(
                self.send(msg["from"], f"⚠ I need your OK on the PC for: {summary}. It waits 2 minutes."))

        unsub = self.s.bus.subscribe(EventType.APPROVAL_REQUIRED, on_approval)
        try:
            result = await self.orch.submit(text[:4000], modality="whatsapp")
        finally:
            unsub()
        reply = result.text or "Done."
        if contains_secret(reply):
            reply = "The answer contained what looks like a password or key, so I'm not sending it over WhatsApp. It's on the PC."
        for part in split_reply(reply):
            await self.send(msg["from"], part)

    async def _transcribe(self, media_id: str) -> str:
        stt = self.s.stt
        if stt is None:
            return ""
        token = keys.read_key("whatsapp_token")
        auth = {"Authorization": f"Bearer {token}"}
        meta = await self._http.get(f"{GRAPH}/{media_id}", headers=auth)
        url = meta.json().get("url", "") if meta.status_code == 200 else ""
        if not url.startswith("https://"):
            return ""
        audio = await self._http.get(url, headers=auth)
        if audio.status_code != 200 or len(audio.content) > 16_000_000:
            return ""
        with tempfile.TemporaryDirectory(prefix="nexus-wa-") as tmp:
            path = Path(tmp) / "note.ogg"
            path.write_bytes(audio.content)
            return (await stt.transcribe_file(path)).strip()

    async def _read_receipt(self, message_id: str) -> None:
        try:
            await self._http.post(f"{GRAPH}/{self.cfg.phone_number_id}/messages",
                                  headers={"Authorization": f"Bearer {keys.read_key('whatsapp_token')}"},
                                  json={"messaging_product": "whatsapp", "status": "read", "message_id": message_id})
        except httpx.HTTPError:
            pass

    async def send(self, to: str, text: str) -> bool:
        r = await self._http.post(f"{GRAPH}/{self.cfg.phone_number_id}/messages",
                                  headers={"Authorization": f"Bearer {keys.read_key('whatsapp_token')}"},
                                  json={"messaging_product": "whatsapp", "to": to, "type": "text",
                                        "text": {"body": text[:4096], "preview_url": False}})
        if r.status_code != 200:
            log.warning("WhatsApp send failed: %s", r.text[:200])
            return False
        return True
