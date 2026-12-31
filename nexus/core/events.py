"""Typed events exchanged between NEXUS subsystems."""

from __future__ import annotations

import contextvars
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any
from uuid import uuid4


class EventType(StrEnum):
    """Well-known event types. Free-form strings are also accepted."""

    APP_STARTED = "app.started"
    APP_STOPPING = "app.stopping"

    WAKE_WORD_DETECTED = "voice.wake_word"
    SPEECH_STARTED = "voice.speech_started"
    SPEECH_RECOGNIZED = "voice.speech_recognized"
    TTS_STARTED = "voice.tts_started"
    TTS_FINISHED = "voice.tts_finished"

    USER_REQUEST = "conversation.user_request"
    RESPONSE_CHUNK = "conversation.response_chunk"
    RESPONSE_GENERATED = "conversation.response"

    TOOL_REQUESTED = "tool.requested"
    TOOL_STARTED = "tool.started"
    TOOL_COMPLETED = "tool.completed"
    TOOL_FAILED = "tool.failed"
    APPROVAL_REQUIRED = "tool.approval_required"

    NOTIFICATION = "notification.received"
    MEMORY_UPDATED = "memory.updated"
    VISION_COMPLETED = "vision.completed"

    STATE_CHANGED = "system.state_changed"
    HEALTH_CHANGED = "system.health_changed"
    ERROR = "system.error"

    CLOUD_REQUEST = "ai.cloud_request"  # a request is going to (or came back from) a cloud model
    AGENT_UPDATE = "agent.update"  # agent mode: plan, step, state changes


# The trace of the request currently being handled. Events created without an
# explicit trace_id inherit it, so one user request can be followed end to end.
current_trace: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "nexus_trace", default=None
)


def new_trace_id() -> str:
    return uuid4().hex[:16]


def _default_trace() -> str:
    return current_trace.get() or new_trace_id()


@dataclass(frozen=True, slots=True)
class Event:
    type: str
    payload: dict[str, Any] = field(default_factory=dict)
    source: str = "nexus"
    trace_id: str = field(default_factory=_default_trace)
    event_id: str = field(default_factory=lambda: uuid4().hex)
    timestamp: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc)
    )

    @property
    def name(self) -> str:
        """Backward-compatible alias for :attr:`type`."""
        return str(self.type)

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": str(self.type),
            "payload": self.payload,
            "source": self.source,
            "trace_id": self.trace_id,
            "event_id": self.event_id,
            "timestamp": self.timestamp.isoformat(),
        }
