
from pathlib import Path

from nexus.brain.context import ConversationContext
from nexus.brain.llm import OllamaClient, OllamaError
from nexus.brain.personality import NEXUS_SYSTEM_PROMPT
from nexus.brain.router import ModelRouter, ModelTier
from nexus.memory.database import MemoryDatabase


class NexusAssistant:
    def __init__(
        self,
        tier: ModelTier = ModelTier.NORMAL,
        memory_path: str | Path = "data/nexus_memory.db",
    ) -> None:
        self.router = ModelRouter()
        self.tier = tier
        self.client = OllamaClient()
        self.memory = MemoryDatabase(memory_path)

        self.context = ConversationContext(
            system_prompt=NEXUS_SYSTEM_PROMPT,
        )

        self.conversation_id = self._restore_conversation()

    def _restore_conversation(self) -> int:
        """Resume the latest conversation or create one if none exists."""
        conversations = self.memory.list_conversations(limit=1)

        if not conversations:
            return self.memory.create_conversation("NEXUS conversation")

        conversation_id = int(conversations[0]["id"])
        stored_messages = self.memory.load_messages(
            conversation_id,
            limit=self.context.max_messages,
        )

        # Restore conversational messages, never the old system prompt
        # or stale window addresses.
        self.context.messages = [
            {
                "role": "system",
                "content": self.context.system_prompt,
            },
            *(
                {
                    "role": message["role"],
                    "content": message["content"],
                }
                for message in stored_messages
            ),
        ]

        return conversation_id

    async def respond(self, user_text: str) -> str:
        """Generate a response and persist the successful conversation turn."""
        self.context.add_user(user_text)
        model = self.router.select(self.tier)

        try:
            response = await self.client.chat(
                self.context.get_messages(),
                model=model,
            )
        except OllamaError:
            self.context.messages.pop()
            raise

        try:
            self.memory.save_turn(
                self.conversation_id,
                user_text,
                response,
            )
        except Exception:
            # Keep the in-memory context consistent if persistence fails.
            self.context.messages.pop()
            raise

        self.context.add_assistant(response)
        return response

    def set_tier(self, tier: ModelTier) -> None:
        self.tier = tier

    def reset_conversation(self) -> None:
        """Start a new conversation without deleting previous history."""
        self.context.clear()
        self.conversation_id = self.memory.create_conversation(
            "NEXUS conversation"
        )
