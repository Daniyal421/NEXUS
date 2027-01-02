"""Paired phones.

Pairing: the laptop shows a one-time code (as a QR code) that works once, for five minutes.
The phone trades it for its own random device token. Only a SHA-256 hash of each token is
kept, in ``devices.json`` (mode 0600), so the file can't be used to impersonate a phone.
Too many wrong codes or tokens lock pairing for a while.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import asdict, dataclass
from pathlib import Path

CODE_SECONDS = 300
MAX_FAILURES = 8          # per window, from any address
FAILURE_WINDOW = 600
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I


def normalize_code(code: str) -> str:
    return "".join(ch for ch in str(code).upper() if ch in ALPHABET)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass
class Device:
    id: str
    name: str
    token_hash: str
    paired: float
    last_seen: float = 0.0
    can_approve: bool = True


class DeviceStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._devices: dict[str, Device] = {}
        self._code: tuple[str, float] | None = None
        self._failures: list[float] = []
        self._load()

    # ── storage ──────────────────────────────────────────────────────────
    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return
        for d in raw.get("devices", []):
            try:
                dev = Device(**{k: d[k] for k in Device.__dataclass_fields__ if k in d})
            except TypeError:
                continue
            self._devices[dev.id] = dev

    def _save(self) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"devices": [asdict(d) for d in self._devices.values()]}, f, indent=1)
        tmp.replace(self.path)

    # ── pairing ──────────────────────────────────────────────────────────
    def locked(self) -> bool:
        now = time.time()
        self._failures = [t for t in self._failures if now - t < FAILURE_WINDOW]
        return len(self._failures) >= MAX_FAILURES

    def _fail(self) -> None:
        self._failures.append(time.time())

    def new_code(self) -> str:
        """A fresh one-time pairing code (replaces any earlier one)."""
        # 8 characters you can type on a phone (40 bits; it works once, for 5 minutes, 8 tries at most)
        raw = "".join(secrets.choice(ALPHABET) for _ in range(8))
        code = f"{raw[:4]}-{raw[4:]}"
        self._code = (raw, time.time() + CODE_SECONDS)
        return code

    def code_valid_for(self) -> int:
        return max(0, int(self._code[1] - time.time())) if self._code else 0

    def pair(self, code: str, name: str) -> tuple[Device, str] | None:
        """Trade a pairing code for (device, token). The code works once."""
        if self.locked() or not self._code:
            self._fail()
            return None
        want, until = self._code
        if time.time() > until or not hmac.compare_digest(normalize_code(code).encode(), want.encode()):
            self._fail()
            return None
        self._code = None
        token = secrets.token_urlsafe(32)
        clean = " ".join(str(name).split())[:40] or "Phone"
        dev = Device(id=secrets.token_hex(6), name=clean, token_hash=_hash(token), paired=time.time())
        self._devices[dev.id] = dev
        self._save()
        return dev, token

    def authenticate(self, token: str) -> Device | None:
        # A device token is 256 random bits, so guessing one is hopeless and a valid token always
        # works, even while pairing is locked. Otherwise a few stale or mistyped tries would lock
        # out (and make the app forget) every phone that is really paired.
        if not token:
            return None
        h = _hash(str(token))
        for dev in self._devices.values():
            if hmac.compare_digest(h, dev.token_hash):
                dev.last_seen = time.time()
                self._save()
                return dev
        self._fail()
        return None

    def known(self, token: str) -> bool:
        """Is this a paired device's token? (No side effects.)"""
        h = _hash(str(token)) if token else ""
        return bool(h) and any(hmac.compare_digest(h, d.token_hash) for d in self._devices.values())

    # ── management ───────────────────────────────────────────────────────
    def list(self) -> list[Device]:
        return sorted(self._devices.values(), key=lambda d: d.paired)

    def get(self, device_id: str) -> Device | None:
        return self._devices.get(device_id)

    def revoke(self, device_id: str) -> bool:
        if self._devices.pop(device_id, None) is None:
            return False
        self._save()
        return True

    def set_can_approve(self, device_id: str, value: bool) -> bool:
        dev = self._devices.get(device_id)
        if dev is None:
            return False
        dev.can_approve = bool(value)
        self._save()
        return True
