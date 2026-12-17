from dataclasses import dataclass
from enum import StrEnum


class NexusMode(StrEnum):
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"
    EXECUTING = "executing"
    INTERRUPTED = "interrupted"
    ERROR = "error"
    STOPPING = "stopping"


@dataclass(slots=True)
class NexusState:
    mode: NexusMode = NexusMode.IDLE
    running: bool = False
    active_task_id: str | None = None
    conversation_id: str | None = None
