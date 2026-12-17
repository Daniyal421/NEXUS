
import logging

from nexus.brain.tool_agent import ToolAgent


class PersistentToolAgent:
    """Persist completed ToolAgent turns without changing its behavior."""

    def __init__(self, agent: ToolAgent) -> None:
        self.agent = agent
        self.logger = logging.getLogger("nexus.runtime")

    async def handle(self, user_text: str) -> str:
        context = self.agent.assistant.context
        previous_messages = list(context.messages)
        previous_confirmation = self.agent.pending_confirmation
        previous_selection = self.agent.pending_window_selection

        try:
            reply = await self.agent.handle(user_text)
        except Exception:
            context.messages = previous_messages
            self.agent.pending_confirmation = previous_confirmation
            self.agent.pending_window_selection = previous_selection
            raise

        # ToolAgent creates new message dictionaries during each turn.
        previous_ids = {id(message) for message in previous_messages}
        new_messages = [
            message
            for message in context.messages
            if id(message) not in previous_ids
        ]

        user_messages = [
            message
            for message in new_messages
            if message.get("role") == "user"
        ]
        assistant_messages = [
            message
            for message in new_messages
            if message.get("role") == "assistant"
        ]

        if not user_messages or not assistant_messages:
            self.logger.warning(
                "Turn returned without a complete user/assistant message pair."
            )
            return reply

        try:
            self.agent.assistant.memory.save_turn(
                self.agent.assistant.conversation_id,
                str(user_messages[-1]["content"]),
                str(assistant_messages[-1]["content"]),
            )
        except Exception:
            self.logger.exception("Could not persist conversation turn.")
            return (
                reply
                + "\n\n[Memory warning: this turn could not be saved.]"
            )

        return reply
