"""Assistant state and component health, published on the event bus."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum

from nexus.core.event_bus import EventBus
from nexus.core.events import Event, EventType


class AssistantState(StrEnum):
    IDLE = "idle"
    LISTENING = "listening"
    PROCESSING = "processing"
    THINKING = "thinking"
    EXECUTING = "executing"
    SPEAKING = "speaking"
    AWAITING_APPROVAL = "awaiting_approval"
    ERROR = "error"


class HealthStatus(StrEnum):
    OK = "ok"
    DEGRADED = "degraded"
    UNAVAILABLE = "unavailable"
    DISABLED = "disabled"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class ComponentHealth:
    name: str
    status: HealthStatus
    detail: str = ""
    checked_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class StateManager:
    """Single owner of the assistant's visible state.

    Only actual transitions publish events, so the UI never animates a state
    that did not happen.
    """

    def __init__(self, bus: EventBus) -> None:
        self._bus = bus
        self._state = AssistantState.IDLE
        self._detail = ""
        self._health: dict[str, ComponentHealth] = {}

    @property
    def state(self) -> AssistantState:
        return self._state

    @property
    def detail(self) -> str:
        return self._detail

    @property
    def health(self) -> dict[str, ComponentHealth]:
        return dict(self._health)

    async def set_state(self, state: AssistantState, detail: str = "") -> None:
        if state == self._state and detail == self._detail:
            return
        previous, self._state, self._detail = self._state, state, detail
        await self._bus.publish(
            Event(
                EventType.STATE_CHANGED,
                {"previous": previous.value, "state": state.value, "detail": detail},
                source="state",
            )
        )

    async def set_health(self, health: ComponentHealth) -> None:
        old = self._health.get(health.name)
        self._health[health.name] = health
        if old is None or old.status != health.status or old.detail != health.detail:
            await self._bus.publish(
                Event(
                    EventType.HEALTH_CHANGED,
                    {"component": health.name, "status": health.status.value, "detail": health.detail},
                    source="state",
                )
            )
