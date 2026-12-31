"""User approval broker.

Tools that need approval await :meth:`ApprovalBroker.request`. Only a frontend
(terminal prompt, Qt dialog, spoken yes/no) calls :meth:`resolve`. Unanswered
requests are denied after a timeout; nothing is ever approved by default.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from nexus.core.event_bus import EventBus
from nexus.core.events import Event, EventType

log = logging.getLogger("nexus.approval")


@dataclass(slots=True)
class ApprovalRequest:
    tool: str
    summary: str
    level: int
    reason: str
    arguments: dict[str, Any]
    model_reason: str = ""
    preview: str = ""  # e.g. a diff of the change
    id: str = field(default_factory=lambda: uuid4().hex[:12])
    created: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "tool": self.tool,
            "summary": self.summary,
            "level": self.level,
            "reason": self.reason,
            "arguments": self.arguments,
            "model_reason": self.model_reason,
            "preview": self.preview,
        }


class ApprovalBroker:
    def __init__(self, bus: EventBus, *, timeout: float = 120.0) -> None:
        self.bus = bus
        self.timeout = timeout
        self._pending: dict[str, tuple[ApprovalRequest, asyncio.Future[bool]]] = {}

    @property
    def pending(self) -> list[ApprovalRequest]:
        return [req for req, _ in self._pending.values()]

    async def request(self, req: ApprovalRequest) -> bool:
        future: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self._pending[req.id] = (req, future)
        try:
            await self.bus.publish(Event(EventType.APPROVAL_REQUIRED, req.to_dict(), source="approval"))
            return await asyncio.wait_for(asyncio.shield(future), self.timeout)
        except TimeoutError:
            log.info("Approval %s for %s timed out; denied", req.id, req.tool)
            return False
        finally:
            self._pending.pop(req.id, None)
            await self.bus.publish(
                Event("tool.approval_resolved", {"id": req.id, "approved": future.done() and not future.cancelled() and future.result()}, source="approval")
            )

    def resolve(self, request_id: str, approved: bool) -> bool:
        entry = self._pending.get(request_id)
        if entry is None:
            return False
        _, future = entry
        if not future.done():
            future.get_loop().call_soon_threadsafe(
                lambda: future.done() or future.set_result(bool(approved))
            )
        return True

    def resolve_latest(self, approved: bool) -> bool:
        """Answer the most recent request (used by spoken "yes"/"no")."""
        if not self._pending:
            return False
        return self.resolve(next(reversed(self._pending)), approved)

    def deny_all(self) -> None:
        for request_id in list(self._pending):
            self.resolve(request_id, False)
