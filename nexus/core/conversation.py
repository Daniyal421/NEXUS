"""Short-term conversational state on top of the persistent store."""

from __future__ import annotations

from collections import deque

from nexus.ai.provider import ChatMessage
from nexus.memory.store import Store


class Conversation:
    def __init__(self, store: Store, history_limit: int = 24) -> None:
        self.store = store
        self.history_limit = history_limit
        self.conversation_id = self._resume_or_create(store)
        # Tool exchanges of the last few turns (not persisted): lets "open it"
        # refer to something a tool just found.
        self._working: deque[list[ChatMessage]] = deque(maxlen=2)

    @staticmethod
    def _resume_or_create(store: Store, idle_minutes: float = 30) -> int:
        """Continue the last conversation only if it was active recently.

        Older context comes back through long-term memory instead, so stale
        transcripts do not steer new sessions.
        """
        row = store.one(
            "SELECT id FROM conversations WHERE updated_at >= strftime('%Y-%m-%dT%H:%M:%fZ','now', ?) ORDER BY updated_at DESC LIMIT 1",
            (f"-{int(idle_minutes)} minutes",),
        )
        return int(row["id"]) if row else store.create_conversation("NEXUS")

    def new(self, title: str = "NEXUS") -> int:
        self.conversation_id = self.store.create_conversation(title)
        self._working.clear()
        return self.conversation_id

    def switch(self, conversation_id: int) -> None:
        self.conversation_id = conversation_id
        self._working.clear()

    def history(self) -> list[ChatMessage]:
        rows = self.store.recent_messages(self.conversation_id, self.history_limit)
        return [ChatMessage(r["role"], r["content"]) for r in rows]

    def working_context(self) -> list[ChatMessage]:
        return [m for turn in self._working for m in turn]

    def record_turn(self, user_text: str, reply: str, tool_messages: list[ChatMessage]) -> None:
        self.store.add_message(self.conversation_id, "user", user_text)
        self.store.add_message(self.conversation_id, "assistant", reply)
        if tool_messages:
            self._working.append(tool_messages[-8:])
        count = self.store.one("SELECT COUNT(*) AS n FROM messages WHERE conversation_id=?", (self.conversation_id,))
        if count and count["n"] <= 2:
            self.store.rename_conversation(self.conversation_id, user_text[:60])
