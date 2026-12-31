"""Browser control over WebDriver BiDi (Zen / Firefox), localhost only.

Zen must be started with ``--remote-debugging-port <port>`` (``nexus
--setup-browser`` arranges that). NEXUS holds one BiDi session on the user's
real profile, so it sees and drives the tabs the user already has open.

Page scripts run in a private sandbox realm ("nexus"): the page cannot see or
tamper with them, and they cannot be called by the page. Clicks and keys are
sent as real input events (``input.performActions``), so sites behave as if the
user acted.

The protocol client is self-contained: a minimal RFC 6455 WebSocket client on
asyncio streams (text frames, ping/pong, fragmentation, close) — no dependency.
"""

from __future__ import annotations

import asyncio
import base64
import itertools
import json
import logging
import os
import re
import shutil
from pathlib import Path
import struct
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

log = logging.getLogger("nexus.desktop.browser")

SANDBOX = "nexus"


class BrowserError(RuntimeError):
    pass


class BrowserUnavailable(BrowserError):
    pass


# ── WebSocket ────────────────────────────────────────────────────────────


class WebSocket:
    """Just enough of RFC 6455 for a localhost JSON-RPC peer."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.reader = reader
        self.writer = writer
        self.closed = False
        self._write_lock = asyncio.Lock()

    @classmethod
    async def connect(cls, host: str, port: int, path: str, *, timeout: float = 5.0) -> "WebSocket":
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port, limit=2**24), timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        writer.write(
            f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode()
        )
        await writer.drain()
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout)
        status = head.split(b"\r\n", 1)[0].decode(errors="replace")
        if " 101 " not in status + " ":
            writer.close()
            raise BrowserError(f"WebSocket handshake refused: {status}")
        return cls(reader, writer)

    async def _send_frame(self, opcode: int, payload: bytes) -> None:
        mask = os.urandom(4)
        n = len(payload)
        if n < 126:
            header = struct.pack("!BB", 0x80 | opcode, 0x80 | n)
        elif n < 65536:
            header = struct.pack("!BBH", 0x80 | opcode, 0x80 | 126, n)
        else:
            header = struct.pack("!BBQ", 0x80 | opcode, 0x80 | 127, n)
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        async with self._write_lock:
            self.writer.write(header + mask + masked)
            await self.writer.drain()

    async def send(self, text: str) -> None:
        if self.closed:
            raise BrowserError("connection closed")
        await self._send_frame(0x1, text.encode())

    async def recv(self) -> str | None:
        """Next text message, or None when the peer closes."""
        parts: list[bytes] = []
        while True:
            try:
                b0, b1 = await self.reader.readexactly(2)
                n = b1 & 0x7F
                if n == 126:
                    (n,) = struct.unpack("!H", await self.reader.readexactly(2))
                elif n == 127:
                    (n,) = struct.unpack("!Q", await self.reader.readexactly(8))
                mask = await self.reader.readexactly(4) if b1 & 0x80 else b""
                data = await self.reader.readexactly(n)
            except (asyncio.IncompleteReadError, ConnectionError):
                self.closed = True
                return None
            if mask:
                data = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
            opcode = b0 & 0x0F
            if opcode == 0x8:  # close
                self.closed = True
                try:
                    await self._send_frame(0x8, data[:2])
                except Exception:
                    pass
                return None
            if opcode == 0x9:  # ping
                await self._send_frame(0xA, data)
                continue
            if opcode == 0xA:  # pong
                continue
            parts.append(data)
            if b0 & 0x80:
                return b"".join(parts).decode("utf-8", errors="replace")

    async def close(self) -> None:
        if not self.closed:
            self.closed = True
            try:
                await self._send_frame(0x8, struct.pack("!H", 1000))
            except Exception:
                pass
        self.writer.close()


# ── Page scripts (run in the sandbox realm) ─────────────────────────────

_SNAPSHOT_JS = r"""
(maxText, maxEls) => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const visible = el => {
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05;
  };
  const near = el => { const r = el.getBoundingClientRect(); return r.bottom > -50 && r.top < innerHeight * 1.5 && r.right > 0 && r.left < innerWidth; };
  const fieldLabel = el => {
    if (el.labels && el.labels.length) return clean(el.labels[0].innerText);
    const by = el.getAttribute('aria-labelledby');
    if (by) { const t = by.split(/\s+/).map(i => document.getElementById(i)).filter(Boolean).map(n => n.innerText).join(' '); if (clean(t)) return clean(t); }
    return '';
  };
  const SEL = 'a[href],button,input:not([type=hidden]),textarea,select,summary,[role=button],[role=link],[role=tab],[role=menuitem],[role=checkbox],[role=radio],[role=switch],[role=option],[role=textbox],[role=searchbox],[role=combobox],[contenteditable=""],[contenteditable="true"]';
  const els = [], out = [];
  for (const el of document.querySelectorAll(SEL)) {
    if (out.length >= maxEls) break;
    if (!visible(el) || !near(el)) continue;
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    const editable = el.isContentEditable || tag === 'textarea' || tag === 'select' ||
      (tag === 'input' && !['checkbox', 'radio', 'submit', 'button', 'reset', 'image', 'file', 'range', 'color'].includes(type));
    let role = el.getAttribute('role') || (tag === 'a' ? 'link' : tag === 'button' || ['submit', 'button', 'reset', 'image'].includes(type) ? 'button' : editable ? (tag === 'select' ? 'select' : 'textbox') : (type || tag));
    let label = clean(el.getAttribute('aria-label') || fieldLabel(el) || el.getAttribute('placeholder') || el.getAttribute('title') || el.getAttribute('alt') || '');
    if (!label && !editable) label = clean(el.innerText || el.value || '');
    if (!label && editable) label = clean(el.getAttribute('name') || el.id || '');
    if (!label && !editable) { const img = el.querySelector('img[alt],svg[aria-label]'); if (img) label = clean(img.getAttribute('alt') || img.getAttribute('aria-label')); }
    if (!label && !editable) continue;
    const item = { id: els.length + 1, role, label: label.slice(0, 90) };
    if (type === 'password') item.password = true;
    else if (editable && tag !== 'select' && !/^cc-/.test(el.getAttribute('autocomplete') || '')) {
      const v = clean(el.isContentEditable ? el.innerText : el.value);
      if (v) item.value = v.slice(0, 80);
    }
    if (tag === 'a') { try { const u = new URL(el.href); item.href = (u.host + u.pathname).slice(0, 80); } catch (e) {} }
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') item.disabled = true;
    if (['checkbox', 'radio'].includes(type) || ['checkbox', 'radio', 'switch'].includes(role)) item.checked = !!(el.checked || el.getAttribute('aria-checked') === 'true');
    els.push(el); out.push(item);
  }
  globalThis.__nx = els;
  globalThis.__nxUrl = location.href;
  const root = document.querySelector('main, [role=main], article') || document.body;
  let text = (root ? root.innerText : '').replace(/[ \t]+/g, ' ').replace(/\n\s*\n+/g, '\n').trim();
  const truncated = text.length > maxText;
  if (truncated) text = text.slice(0, maxText);
  const active = document.activeElement;
  return JSON.stringify({
    title: document.title, url: location.href, text, truncated, elements: out,
    scroll: { y: Math.round(scrollY), max: Math.max(0, Math.round(document.documentElement.scrollHeight - innerHeight)) },
    focused: active && active !== document.body ? clean(active.getAttribute('aria-label') || active.getAttribute('placeholder') || active.getAttribute('name') || active.tagName) : '',
  });
}
"""

# Resolve an element from the last snapshot by number or by visible text.
_RESOLVE_JS = r"""
(ref) => {
  const els = globalThis.__nx;
  if (!els || globalThis.__nxUrl !== location.href) return JSON.stringify({ error: 'stale' });
  let idx = -1;
  if (/^\d+$/.test(ref)) idx = parseInt(ref, 10) - 1;
  else {
    const q = ref.toLowerCase().replace(/\s+/g, ' ').trim();
    const lab = el => ((el.getAttribute('aria-label') || '') + ' ' + (el.innerText || el.value || el.getAttribute('placeholder') || el.getAttribute('title') || '')).toLowerCase().replace(/\s+/g, ' ').trim();
    const scored = els.map((el, i) => { const l = lab(el); const a = (el.getAttribute('aria-label') || '').toLowerCase().trim(); const t = (el.innerText || '').toLowerCase().replace(/\s+/g, ' ').trim();
      return [a === q || t === q ? 3 : (a.startsWith(q) || t.startsWith(q)) ? 2 : l.includes(q) ? 1 : 0, i]; }).filter(s => s[0] > 0);
    if (scored.length) { scored.sort((x, y) => y[0] - x[0] || x[1] - y[1]); idx = scored[0][1]; }
  }
  const el = els[idx];
  if (!el || !el.isConnected) return JSON.stringify({ error: 'missing' });
  const tag = el.tagName.toLowerCase(), type = (el.getAttribute('type') || '').toLowerCase();
  return JSON.stringify({
    index: idx + 1, tag, type, role: el.getAttribute('role') || '',
    label: ((el.getAttribute('aria-label') || el.innerText || el.value || el.getAttribute('placeholder') || '') + '').replace(/\s+/g, ' ').trim().slice(0, 90),
    password: type === 'password', editable: el.isContentEditable || tag === 'textarea' || tag === 'input' || tag === 'select',
    multiline: el.isContentEditable || tag === 'textarea',
    searchy: type === 'search' || ['searchbox', 'combobox'].includes(el.getAttribute('role') || '') || /^(q|query|search|search_query|keywords?)$/i.test(el.getAttribute('name') || ''),
    form: !!el.form, submit: type === 'submit' || (tag === 'button' && (el.getAttribute('type') || 'submit') === 'submit' && !!el.form),
    disabled: !!el.disabled || el.getAttribute('aria-disabled') === 'true',
  });
}
"""

_ELEMENT_JS = r"""
(idx) => { const el = (globalThis.__nx || [])[idx - 1]; if (!el) return null; el.scrollIntoView({ block: 'center', inline: 'center' }); return el; }
"""

_FOCUS_CLEAR_JS = r"""
(idx, clear) => {
  const el = (globalThis.__nx || [])[idx - 1];
  if (!el) return false;
  el.focus();
  if (clear) {
    if ('select' in el && typeof el.select === 'function' && el.tagName !== 'SELECT') el.select();
    else if (el.isContentEditable) { const r = document.createRange(); r.selectNodeContents(el); const s = getSelection(); s.removeAllRanges(); s.addRange(r); }
  }
  return true;
}
"""

_FOCUSED_JS = r"""
() => {
  const el = document.activeElement;
  if (!el || el === document.body) return JSON.stringify({});
  const type = (el.getAttribute('type') || '').toLowerCase();
  return JSON.stringify({ tag: el.tagName.toLowerCase(), type, password: type === 'password', multiline: el.isContentEditable || el.tagName === 'TEXTAREA',
    searchy: type === 'search' || ['searchbox', 'combobox'].includes(el.getAttribute('role') || '') || /^(q|query|search|search_query|keywords?)$/i.test(el.getAttribute('name') || '') });
}
"""

KEYS = {
    "enter": "\ue007", "return": "\ue007", "tab": "\ue004", "escape": "\ue00c", "esc": "\ue00c",
    "backspace": "\ue003", "delete": "\ue017", "space": " ", "up": "\ue013", "down": "\ue015",
    "left": "\ue012", "right": "\ue014", "pageup": "\ue00e", "pagedown": "\ue00f", "home": "\ue011", "end": "\ue010",
    "f5": "\ue035", "f11": "\ue03b",
}
MODIFIERS = {"ctrl": "\ue009", "control": "\ue009", "shift": "\ue008", "alt": "\ue00a", "super": "\ue03d", "meta": "\ue03d"}


@dataclass(slots=True)
class Tab:
    context: str
    url: str
    title: str
    active: bool
    number: int

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"tab": self.number, "title": self.title or "(untitled)", "site": short_url(self.url)}
        if self.active:
            d["active"] = True
        return d


def short_url(url: str) -> str:
    try:
        u = urlparse(url)
    except ValueError:
        return url[:80]
    if u.scheme in ("http", "https"):
        path = u.path if len(u.path) <= 40 else u.path[:40] + "…"
        return (u.netloc.removeprefix("www.") + (path if path != "/" else ""))[:90]
    return url[:80]


def normalise_url(text: str) -> str | None:
    """'youtube.com' → 'https://youtube.com'. Only http(s) and about:blank are allowed."""
    t = text.strip()
    if t in ("about:blank", "about:newtab"):
        return "about:blank"
    if not re.match(r"^[a-z][a-z0-9+.-]*://", t, re.I):
        if " " in t or "." not in t:
            return None
        t = "https://" + t
    try:
        u = urlparse(t)
    except ValueError:
        return None
    if u.scheme not in ("http", "https") or not u.netloc:
        return None
    return u.geturl()


# ── NEXUS's own profile ──────────────────────────────────────────────────
# Only ever applied to NEXUS's own profile directory, never to the user's Zen profiles.
PROFILE_PREFS = {
    # extensions dropped into the profile's extensions/ folder (uBlock) are enabled without a prompt
    "extensions.autoDisableScopes": 0,
    "extensions.enabledScopes": 15,
    # songs start without a click (the window is hidden, nobody can press play)
    "media.autoplay.default": 0,
    "media.autoplay.blocking_policy": 0,
    # no first-run pages, default-browser nags or session-restore prompts in a window nobody sees
    "browser.shell.checkDefaultBrowser": False,
    "browser.aboutwelcome.enabled": False,
    "browser.startup.homepage_override.mstone": "ignore",
    "browser.sessionstore.resume_from_crash": False,
    "datareporting.policy.dataSubmissionEnabled": False,
    "toolkit.telemetry.reportingpolicy.firstRun": False,
}
UBLOCK_ID = "uBlock0@raymondhill.net"
UBLOCK_URL = "https://addons.mozilla.org/firefox/downloads/latest/ublock-origin/latest.xpi"
_PREFS_MARK = "// Managed by NEXUS (its own browser profile)"


def profile_user_js(prefs: dict[str, Any] = PROFILE_PREFS) -> str:
    lines = [_PREFS_MARK]
    for k, v in prefs.items():
        lines.append(f"user_pref({json.dumps(k)}, {json.dumps(v)});")
    return "\n".join(lines) + "\n"


def _valid_ublock(data: bytes) -> bool:
    """A real uBlock Origin package: a zip whose manifest names its add-on id.
    (Zen itself also checks Mozilla's signature before enabling it.)"""
    import io
    import zipfile

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            manifest = json.loads(z.read("manifest.json"))
    except (zipfile.BadZipFile, KeyError, ValueError):
        return False
    gecko = (manifest.get("browser_specific_settings") or manifest.get("applications") or {}).get("gecko", {})
    return gecko.get("id") == UBLOCK_ID


async def fetch_ublock(dest: Path) -> bool:
    """Download uBlock Origin from addons.mozilla.org into the profile (once)."""
    import httpx

    from nexus.tools.web import _check_each_hop

    try:
        async with httpx.AsyncClient(timeout=25, follow_redirects=True,
                                     event_hooks={"request": [_check_each_hop]}) as c:
            r = await c.get(UBLOCK_URL)
            r.raise_for_status()
    except Exception as exc:
        log.warning("Couldn't download uBlock Origin for NEXUS's browser: %s", exc)
        return False
    if not _valid_ublock(r.content):
        log.warning("The uBlock Origin download didn't look right; not installing it")
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")
    tmp.write_bytes(r.content)
    tmp.replace(dest)
    log.info("Installed uBlock Origin in NEXUS's browser profile (%d KB)", len(r.content) // 1024)
    return True


async def prepare_profile(profile: Path, *, adblock: bool = True) -> None:
    user_js = profile / "user.js"
    want = profile_user_js()
    try:
        if not user_js.exists() or user_js.read_text() != want:
            user_js.write_text(want)
    except OSError as exc:
        log.warning("Couldn't write NEXUS's browser preferences: %s", exc)
    xpi = profile / "extensions" / f"{UBLOCK_ID}.xpi"
    if adblock and not xpi.exists():
        await fetch_ublock(xpi)


class Browser:
    """One BiDi session, connected lazily and re-established when the browser restarts."""

    def __init__(self, config: Any, hyprland: Any = None) -> None:
        self.config = config
        self.hyprland = hyprland
        self._ws: WebSocket | None = None
        self._reader: asyncio.Task[None] | None = None
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._connect_lock = asyncio.Lock()
        self._last_tabs: list[Tab] = []

    # ── connection ───────────────────────────────────────────────────────
    @property
    def port(self) -> int:
        return int(self.config.debugging_port)

    @property
    def connected(self) -> bool:
        return self._ws is not None and not self._ws.closed

    def installed(self) -> bool:
        return bool(shutil.which(self.config.executable))

    async def _port_open(self) -> bool:
        try:
            _, w = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", self.port), 0.5)
            w.close()
            return True
        except (OSError, TimeoutError):
            return False

    @property
    def own_profile(self) -> bool:
        return bool(getattr(self.config, "own_profile", False))

    def profile_dir(self) -> Path:
        configured = getattr(self.config, "profile_dir", "")
        if configured:
            return Path(configured).expanduser()
        from nexus.core.paths import resolve_paths

        return resolve_paths().data_dir / "browser-profile"

    async def _browser_running(self) -> bool:
        pattern = ["-f", "--", f"--profile {self.profile_dir()}"] if self.own_profile else ["-x", "zen-bin"]
        proc = await asyncio.create_subprocess_exec("pgrep", *pattern, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        return await proc.wait() == 0

    async def ensure(self, *, launch: bool = True) -> None:
        if self.connected:
            return
        async with self._connect_lock:
            if self.connected:
                return
            if not await self._port_open():
                if await self._browser_running():
                    raise BrowserUnavailable(
                        "NEXUS's browser is open but its remote control isn't answering; close it and try again."
                        if self.own_profile else
                        "Zen is open but wasn't started with remote control enabled. "
                        "Close Zen completely and open it again (it will be enabled from then on)."
                    )
                if not launch or not self.config.launch_if_closed:
                    raise BrowserUnavailable("Zen isn't running.")
                await self._launch()
            await self._open_session()

    async def _launch(self) -> None:
        from nexus.core import process

        exe = shutil.which(self.config.executable)
        if not exe:
            raise BrowserUnavailable(f"{self.config.executable} is not installed")
        argv = [exe]
        if self.own_profile:
            profile = self.profile_dir()
            profile.mkdir(parents=True, exist_ok=True, mode=0o700)
            await prepare_profile(profile, adblock=bool(getattr(self.config, "adblock", True)))
            # its own instance: never shares a window, cookie or flag with your everyday Zen
            argv += ["--no-remote", "--profile", str(profile), "--name", self.config.window_class,
                     "--class", self.config.window_class]
        argv += ["--remote-debugging-port", str(self.port)]
        log.info("Starting %s with remote control on port %d%s", exe, self.port, " (NEXUS's own profile)" if self.own_profile else "")
        process.spawn_detached(argv)
        for _ in range(80):
            await asyncio.sleep(0.25)
            if await self._port_open():
                await asyncio.sleep(0.5)  # let the first window finish restoring
                await self._tuck_away()
                return
        raise BrowserUnavailable("Started Zen, but its remote-control port never opened.")

    async def _open_session(self) -> None:
        try:
            ws = await WebSocket.connect("127.0.0.1", self.port, "/session")
        except (OSError, TimeoutError, BrowserError) as exc:
            raise BrowserUnavailable(f"Couldn't connect to Zen's remote-control port: {exc}") from exc
        self._ws = ws
        self._reader = asyncio.create_task(self._read_loop(ws), name="browser-bidi")
        try:
            await self.command("session.new", {"capabilities": {"alwaysMatch": {"unhandledPromptBehavior": {"default": "ignore"}}}})
        except BrowserError as exc:
            await self.close()
            if "maximum number of active sessions" in str(exc).lower():
                raise BrowserUnavailable(
                    "Zen's remote control is still held by an earlier NEXUS run that didn't exit cleanly "
                    "(or by another automation tool). Restart Zen once to release it."
                ) from exc
            raise
        log.info("Connected to the browser over WebDriver BiDi")

    async def _read_loop(self, ws: WebSocket) -> None:
        try:
            while True:
                text = await ws.recv()
                if text is None:
                    break
                try:
                    msg = json.loads(text)
                except json.JSONDecodeError:
                    continue
                fut = self._pending.pop(msg.get("id"), None) if "id" in msg else None
                if fut is not None and not fut.done():
                    if msg.get("type") == "error":
                        fut.set_exception(BrowserError(f"{msg.get('error')}: {msg.get('message', '')[:300]}"))
                    else:
                        fut.set_result(msg.get("result", {}))
        finally:
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(BrowserUnavailable("The browser connection closed (was Zen closed?)."))
            self._pending.clear()
            if self._ws is ws:
                self._ws = None
            log.info("Browser connection closed")

    async def command(self, method: str, params: dict[str, Any] | None = None, *, timeout: float = 15.0) -> Any:
        if not self.connected:
            raise BrowserUnavailable("not connected to the browser")
        assert self._ws is not None
        msg_id = next(self._ids)
        fut: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._pending[msg_id] = fut
        await self._ws.send(json.dumps({"id": msg_id, "method": method, "params": params or {}}))
        try:
            return await asyncio.wait_for(fut, timeout)
        except TimeoutError:
            self._pending.pop(msg_id, None)
            raise BrowserError(f"the browser did not answer {method} within {timeout:.0f}s") from None

    async def close(self) -> None:
        """End the session, then disconnect. Zen does not end a session when its
        connection drops, and allows only one, so skipping session.end would
        lock NEXUS out until Zen restarts."""
        if self.connected:
            try:
                await self.command("session.end", timeout=2)
            except Exception:
                pass
        ws, self._ws = self._ws, None
        if ws is not None:
            await ws.close()
        if self._reader is not None:
            self._reader.cancel()
            self._reader = None

    async def quit(self) -> bool:
        """Quit NEXUS's own browser instance (only ever its own profile). False if it wasn't open."""
        if not self.own_profile or not await self._browser_running():
            return False
        if self.connected:
            try:
                await self.command("browser.close", timeout=3)
            except Exception:
                pass
        await self.close()
        for _ in range(20):
            if not await self._browser_running():
                return True
            await asyncio.sleep(0.25)
        proc = await asyncio.create_subprocess_exec("pkill", "-f", "--", f"--profile {self.profile_dir()}",
                                                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        await proc.wait()
        return True

    # ── scripting ────────────────────────────────────────────────────────
    async def call(self, context: str, function: str, *args: Any, timeout: float = 10.0, raw: bool = False,
                   page_realm: bool = False) -> Any:
        """Call a sandboxed function in a tab. Arguments are strings, numbers or booleans."""
        def arg(v: Any) -> dict[str, Any]:
            if isinstance(v, bool):
                return {"type": "boolean", "value": v}
            if isinstance(v, (int, float)):
                return {"type": "number", "value": v}
            return {"type": "string", "value": str(v)}

        result = await self.command("script.callFunction", {
            "functionDeclaration": function, "awaitPromise": True,
            "target": {"context": context} if page_realm else {"context": context, "sandbox": SANDBOX},
            "arguments": [arg(a) for a in args], "resultOwnership": "none",
        }, timeout=timeout)
        if result.get("type") == "exception":
            details = result.get("exceptionDetails", {})
            raise BrowserError(f"page script failed: {details.get('text', 'error')[:200]}")
        value = result.get("result", {})
        if raw:
            return value
        if value.get("type") == "string":
            try:
                return json.loads(value["value"])
            except (json.JSONDecodeError, KeyError):
                return value.get("value")
        return value.get("value")

    # ── tabs ─────────────────────────────────────────────────────────────
    async def tabs(self) -> list[Tab]:
        await self.ensure()
        tree = await self.command("browsingContext.getTree", {"maxDepth": 0})
        contexts = tree.get("contexts", [])

        async def probe(ctx: dict[str, Any]) -> tuple[str, bool]:
            try:
                info = await self.call(ctx["context"], "() => JSON.stringify([document.title, document.visibilityState])", timeout=1.5)
                return str(info[0]), info[1] == "visible"
            except (BrowserError, TypeError, IndexError):
                return "", False

        probes = await asyncio.gather(*(probe(c) for c in contexts))
        tabs = [Tab(c["context"], c.get("url", ""), title, visible, i + 1) for i, (c, (title, visible)) in enumerate(zip(contexts, probes))]
        self._last_tabs = tabs
        return tabs

    async def active_tab(self) -> Tab | None:
        tabs = await self.tabs()
        visible = [t for t in tabs if t.active]
        return visible[0] if visible else (tabs[-1] if tabs else None)

    async def find_tab(self, query: str | int | None) -> Tab:
        """Active tab when query is empty; else a tab number, or title/site fragment."""
        tabs = await self.tabs()
        if not tabs:
            raise BrowserError("No tabs are open.")
        if query in (None, "", "active", "current"):
            active = [t for t in tabs if t.active]
            return active[0] if active else tabs[-1]
        q = str(query).strip().casefold()
        if q.isdigit():
            n = int(q)
            for t in tabs:
                if t.number == n:
                    return t
            raise BrowserError(f"There is no tab {n} (there are {len(tabs)}).")
        scored = []
        for t in tabs:
            title, site = t.title.casefold(), short_url(t.url).casefold()
            if q == title or q == site:
                scored.append((3, t))
            elif site.startswith(q) or q in site.split("/")[0]:
                scored.append((2, t))
            elif q in title or q in t.url.casefold():
                scored.append((1, t))
        if not scored:
            raise BrowserError(f"No open tab matches {query!r}.")
        top = max(s for s, _ in scored)
        best = [t for s, t in scored if s == top]
        best.sort(key=lambda t: not t.active)
        return best[0]

    async def refresh(self, tab: Tab) -> Tab:
        """The same tab (by context) with its current URL and title."""
        for t in await self.tabs():
            if t.context == tab.context:
                return t
        raise BrowserError("That tab has been closed.")

    async def activate(self, tab: Tab) -> None:
        await self.command("browsingContext.activate", {"context": tab.context})
        await self.focus_window()

    def _is_ours(self, app_class: str) -> bool:
        c = app_class.casefold()
        if self.own_profile:
            return c == self.config.window_class.casefold()
        return c in ("zen", "zen-browser", "zen-alpha", "zen-beta") or c.startswith("zen")

    async def _tuck_away(self) -> None:
        """Hidden mode: make sure NEXUS's window is on the hidden workspace (the Hyprland
        window rule normally does this before it's ever drawn)."""
        h = self.hyprland
        if not (self.own_profile and getattr(self.config, "hidden", False)) or h is None or not h.available:
            return
        try:
            for w in await h.windows():
                if self._is_ours(w.app_class) and "special:nexus" not in str(getattr(w, "workspace", "")):
                    await h.move_to_workspace_name(w.address, "special:nexus")
        except Exception:
            log.debug("Could not hide the browser window", exc_info=True)

    async def focus_window(self) -> None:
        if self.own_profile and getattr(self.config, "hidden", False):
            return  # invisible on purpose: never pull it into view
        h = self.hyprland
        if h is None or not h.available:
            return
        try:
            for w in await h.windows():
                if self._is_ours(w.app_class):
                    await h.focus(w.address)
                    return
        except Exception:
            log.debug("Could not focus the browser window", exc_info=True)

    async def open(self, url: str, *, new_tab: bool = True, wait: str = "interactive") -> Tab:
        await self.ensure()
        if new_tab:
            created = await self.command("browsingContext.create", {"type": "tab", "background": False})
            context = created["context"]
        else:
            context = (await self.find_tab(None)).context
        await self.navigate(context, url, wait=wait)
        await self.command("browsingContext.activate", {"context": context})
        await self.focus_window()
        tab = next((t for t in await self.tabs() if t.context == context), None)
        return tab or Tab(context, url, "", True, 0)

    async def navigate(self, context: str, url: str, *, wait: str = "interactive", timeout: float = 25.0) -> str:
        try:
            result = await self.command("browsingContext.navigate", {"context": context, "url": url, "wait": wait}, timeout=timeout)
            return str(result.get("url", url))
        except BrowserError as exc:
            if "did not answer" in str(exc):
                return url  # slow page: it is still loading, which is fine
            raise

    async def close_tab(self, tab: Tab) -> None:
        await self.command("browsingContext.close", {"context": tab.context, "promptUnload": True})

    async def traverse(self, tab: Tab, delta: int) -> None:
        await self.command("browsingContext.traverseHistory", {"context": tab.context, "delta": delta})

    async def reload(self, tab: Tab) -> None:
        await self.command("browsingContext.reload", {"context": tab.context, "wait": "interactive"}, timeout=25)

    # ── page content and input ───────────────────────────────────────────
    async def snapshot(self, tab: Tab, *, max_text: int = 5000, max_elements: int = 70) -> dict[str, Any]:
        await self.wait_ready(tab)
        data = await self.call(tab.context, _SNAPSHOT_JS, max_text, max_elements, timeout=10)
        if not isinstance(data, dict):
            raise BrowserError("couldn't read the page")
        return data

    async def wait_ready(self, tab: Tab, timeout: float = 8.0) -> None:
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        while loop.time() < end:
            try:
                state = await self.call(tab.context, "() => document.readyState", timeout=2)
                if state in ("interactive", "complete"):
                    return
            except BrowserError:
                pass
            await asyncio.sleep(0.25)

    async def resolve(self, tab: Tab, ref: str | int) -> dict[str, Any]:
        """Element info for a number or visible text from the page; re-reads the page if stale."""
        ref = str(ref).strip()
        info = await self.call(tab.context, _RESOLVE_JS, ref)
        if isinstance(info, dict) and info.get("error") == "stale":
            await self.snapshot(tab, max_text=0)
            info = await self.call(tab.context, _RESOLVE_JS, ref)
        if not isinstance(info, dict) or info.get("error"):
            raise BrowserError(f"No element matches {ref!r} on this page. Read the page again to get current element numbers.")
        return info

    async def _element_ref(self, tab: Tab, index: int) -> dict[str, Any]:
        node = await self.call(tab.context, _ELEMENT_JS, index, raw=True)
        if not isinstance(node, dict) or node.get("type") != "node" or "sharedId" not in node:
            raise BrowserError("That element is no longer on the page.")
        return {"sharedId": node["sharedId"]}

    async def click(self, tab: Tab, index: int, *, double: bool = False) -> None:
        element = await self._element_ref(tab, index)
        await asyncio.sleep(0.15)  # let scrollIntoView settle
        actions: list[dict[str, Any]] = [{"type": "pointerMove", "x": 0, "y": 0, "origin": {"type": "element", "element": element}}]
        for _ in range(2 if double else 1):
            actions += [{"type": "pointerDown", "button": 0}, {"type": "pointerUp", "button": 0}]
        await self.command("input.performActions", {"context": tab.context, "actions": [
            {"type": "pointer", "id": "nexus-mouse", "parameters": {"pointerType": "mouse"}, "actions": actions}
        ]})
        await self.command("input.releaseActions", {"context": tab.context})

    async def type_into(self, tab: Tab, index: int, text: str, *, clear: bool, multiline: bool) -> None:
        await self.click(tab, index)
        await self.call(tab.context, _FOCUS_CLEAR_JS, index, clear)
        keys: list[dict[str, Any]] = []
        if clear:
            keys += [{"type": "keyDown", "value": "\ue003"}, {"type": "keyUp", "value": "\ue003"}]
        for ch in text:
            if ch == "\n":
                if not multiline:
                    continue
                keys += [{"type": "keyDown", "value": "\ue008"}, {"type": "keyDown", "value": "\ue007"}, {"type": "keyUp", "value": "\ue007"}, {"type": "keyUp", "value": "\ue008"}]
            elif ch == "\r":
                continue
            else:
                keys += [{"type": "keyDown", "value": ch}, {"type": "keyUp", "value": ch}]
        for start in range(0, len(keys), 400):
            await self.command("input.performActions", {"context": tab.context, "actions": [
                {"type": "key", "id": "nexus-keyboard", "actions": keys[start:start + 400]}
            ]}, timeout=30)
        await self.command("input.releaseActions", {"context": tab.context})

    async def press(self, tab: Tab, key: str, modifiers: list[str] | None = None) -> None:
        value = KEYS.get(key.casefold(), key if len(key) == 1 else None)
        if value is None:
            raise BrowserError(f"Unknown key {key!r}")
        mods = [MODIFIERS[m.casefold()] for m in modifiers or [] if m.casefold() in MODIFIERS]
        actions = [{"type": "keyDown", "value": m} for m in mods]
        actions += [{"type": "keyDown", "value": value}, {"type": "keyUp", "value": value}]
        actions += [{"type": "keyUp", "value": m} for m in reversed(mods)]
        await self.command("input.performActions", {"context": tab.context, "actions": [{"type": "key", "id": "nexus-keyboard", "actions": actions}]})
        await self.command("input.releaseActions", {"context": tab.context})

    async def focused_field(self, tab: Tab) -> dict[str, Any]:
        info = await self.call(tab.context, _FOCUSED_JS)
        return info if isinstance(info, dict) else {}

    async def scroll(self, tab: Tab, direction: str) -> dict[str, int]:
        js = {
            "down": "() => { scrollBy(0, innerHeight * 0.85); }",
            "up": "() => { scrollBy(0, -innerHeight * 0.85); }",
            "top": "() => { scrollTo(0, 0); }",
            "bottom": "() => { scrollTo(0, document.documentElement.scrollHeight); }",
        }[direction]
        await self.call(tab.context, js)
        await asyncio.sleep(0.2)
        pos = await self.call(tab.context, "() => JSON.stringify({y: Math.round(scrollY), max: Math.max(0, Math.round(document.documentElement.scrollHeight - innerHeight))})")
        return pos if isinstance(pos, dict) else {}

    async def evaluate_json(self, tab: Tab, function: str, *args: Any, timeout: float = 10.0) -> Any:
        return await self.call(tab.context, function, *args, timeout=timeout)
