
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ConversationContext:
    system_prompt: str
    max_messages: int = 40
    messages: list[dict[str, Any]] = field(default_factory=list)

    # Explicit state for resolving references such as "close it".
    last_application: str | None = None
    last_window_address: str | None = None
    last_window_title: str | None = None

    def __post_init__(self) -> None:
        if not self.messages:
            self.messages.append(
                {
                    "role": "system",
                    "content": self.system_prompt,
                }
            )

    def add_user(self, content: str) -> None:
        self.messages.append(
            {
                "role": "user",
                "content": content,
            }
        )
        self._trim()

    def add_assistant(self, content: str) -> None:
        self.messages.append(
            {
                "role": "assistant",
                "content": content,
            }
        )
        self._trim()

    def remember_application(
        self,
        name: str,
        *,
        window_address: str | None = None,
        window_title: str | None = None,
    ) -> None:
        """Remember the most recently targeted application or window."""
        self.last_application = name.strip().lower()
        self.last_window_address = window_address
        self.last_window_title = window_title

    def forget_application(self) -> None:
        self.last_application = None
        self.last_window_address = None
        self.last_window_title = None

    def get_messages(self) -> list[dict[str, Any]]:
        return [message.copy() for message in self.messages]

    def clear(self) -> None:
        self.messages = [
            {
                "role": "system",
                "content": self.system_prompt,
            }
        ]
        self.forget_application()

    def _trim(self) -> None:
        # Preserve the system prompt and trim older conversation turns.
        while len(self.messages) > self.max_messages + 1:
            del self.messages[1]

            if (
                len(self.messages) > 1
                and self.messages[1].get("role") == "assistant"
            ):
                del self.messages[1]
