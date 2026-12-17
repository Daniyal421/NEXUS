import asyncio
import logging
from collections import defaultdict
from collections.abc import Awaitable, Callable

from nexus.core.events import Event

Handler = Callable[[Event], Awaitable[None]]


class EventBus:
    def __init__(self) -> None:
        self._handlers: dict[str, list[Handler]] = defaultdict(list)
        self._logger = logging.getLogger("nexus.events")

    def subscribe(self, event_name: str, handler: Handler) -> None:
        self._handlers[event_name].append(handler)

    async def publish(self, event: Event) -> None:
        self._logger.debug("Event: %s", event.name)

        handlers = (
            self._handlers.get(event.name, [])
            + self._handlers.get("*", [])
        )

        results = await asyncio.gather(
            *(handler(event) for handler in handlers),
            return_exceptions=True,
        )

        for result in results:
            if isinstance(result, BaseException):
                self._logger.error(
                    "Event handler failed: %s",
                    result,
                    exc_info=result,
                )
