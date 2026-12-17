"""Asynchronous publish/subscribe bus.

Handlers may be coroutine functions or plain callables. A failing handler is
logged and never affects the publisher or other handlers. Threads (audio
callbacks, the Qt thread) publish through :meth:`EventBus.publish_threadsafe`.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Any

from nexus.core.events import Event

Handler = Callable[[Event], Awaitable[None] | None]

log = logging.getLogger("nexus.events")


def _matches(pattern: str, event_type: str) -> bool:
    if pattern == "*" or pattern == event_type:
        return True
    if pattern.endswith(".*"):
        return event_type.startswith(pattern[:-1])
    return False


class EventBus:
    def __init__(
        self,
        *,
        history_size: int = 500,
        handler_timeout: float = 10.0,
    ) -> None:
        self._subscriptions: list[tuple[str, Handler]] = []
        self._history: deque[Event] = deque(maxlen=history_size)
        self._handler_timeout = handler_timeout
        self._loop: asyncio.AbstractEventLoop | None = None
        self._pending: set[asyncio.Future[Any]] = set()

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """Set the loop used by :meth:`publish_threadsafe`."""
        self._loop = loop

    def subscribe(self, pattern: str, handler: Handler) -> Callable[[], None]:
        """Subscribe to an exact type, a ``prefix.*`` pattern, or ``*``.

        Returns a function that removes the subscription.
        """
        entry = (pattern, handler)
        self._subscriptions.append(entry)

        def unsubscribe() -> None:
            try:
                self._subscriptions.remove(entry)
            except ValueError:
                pass

        return unsubscribe

    @property
    def history(self) -> list[Event]:
        return list(self._history)

    async def _call(self, handler: Handler, event: Event) -> None:
        try:
            result = handler(event)
            if inspect.isawaitable(result):
                await asyncio.wait_for(result, self._handler_timeout)
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            log.error(
                "Event handler %r timed out on %s", handler, event.type
            )
        except Exception:
            log.exception(
                "Event handler %r failed on %s", handler, event.type
            )

    async def publish(self, event: Event) -> None:
        self._history.append(event)
        log.debug("event %s trace=%s", event.type, event.trace_id)

        handlers = [
            handler
            for pattern, handler in list(self._subscriptions)
            if _matches(pattern, str(event.type))
        ]
        if handlers:
            await asyncio.gather(*(self._call(h, event) for h in handlers))

    def publish_threadsafe(self, event: Event) -> None:
        """Publish from a thread other than the bus's event loop."""
        loop = self._loop
        if loop is None or loop.is_closed():
            log.warning("Dropped %s: event loop not bound", event.type)
            return
        future = asyncio.run_coroutine_threadsafe(self.publish(event), loop)
        self._pending.add(future)
        future.add_done_callback(self._pending.discard)
