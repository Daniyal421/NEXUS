"""Service lifecycle: ordered start, reverse-order stop, isolation of failures."""

from __future__ import annotations

import asyncio
import fcntl
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from nexus.core.state import ComponentHealth, HealthStatus, StateManager

log = logging.getLogger("nexus.lifecycle")


@runtime_checkable
class Service(Protocol):
    name: str

    async def start(self) -> None: ...

    async def stop(self) -> None: ...


@dataclass(slots=True)
class _Entry:
    service: Service
    required: bool
    running: bool = False


class ServiceManager:
    """Starts services in registration order.

    An optional service that fails to start is marked unavailable and NEXUS
    continues; a required one aborts startup.
    """

    def __init__(self, state: StateManager, *, stop_timeout: float = 5.0) -> None:
        self._state = state
        self._entries: list[_Entry] = []
        self._stop_timeout = stop_timeout

    def register(self, service: Service, *, required: bool = False) -> None:
        self._entries.append(_Entry(service, required))

    async def start_all(self) -> None:
        for entry in self._entries:
            name = entry.service.name
            try:
                await entry.service.start()
            except Exception as exc:
                log.exception("Service %s failed to start", name)
                await self._state.set_health(
                    ComponentHealth(name, HealthStatus.UNAVAILABLE, str(exc))
                )
                if entry.required:
                    await self.stop_all()
                    raise
                continue
            entry.running = True
            log.info("Service %s started", name)

    async def stop_all(self) -> None:
        for entry in reversed(self._entries):
            if not entry.running:
                continue
            name = entry.service.name
            try:
                await asyncio.wait_for(entry.service.stop(), self._stop_timeout)
                log.info("Service %s stopped", name)
            except Exception:
                log.exception("Service %s did not stop cleanly", name)
            finally:
                entry.running = False


class InstanceLockError(RuntimeError):
    pass


class SingleInstanceLock:
    """Advisory ``flock`` so two NEXUS instances never fight over the mic."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._fd: int | None = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            raise InstanceLockError(f"Another NEXUS instance holds {self.path}") from None
        os.ftruncate(fd, 0)
        os.write(fd, str(os.getpid()).encode())
        self._fd = fd

    def release(self) -> None:
        if self._fd is not None:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
            os.close(self._fd)
            self._fd = None

    def __enter__(self) -> "SingleInstanceLock":
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()
