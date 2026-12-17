"""Optional: mirror state and audio levels to the older Quickshell overlay.

Enabled with ``ui.quickshell_mirror = true``. Talks to the overlay's socket
($XDG_RUNTIME_DIR/nexus-ui.sock) from one worker thread so the backend loop
never blocks on it; only the newest level is ever sent (no backlog).
"""

from __future__ import annotations

import logging
import queue
import threading
from typing import TYPE_CHECKING

from nexus.core.events import Event, EventType

if TYPE_CHECKING:
    from nexus.core.event_bus import EventBus

log = logging.getLogger("nexus.ui.quickshell")

_STATE_MAP = {
    "idle": "idle", "listening": "listening", "processing": "thinking", "thinking": "thinking",
    "executing": "executing", "awaiting_approval": "executing", "speaking": "speaking", "error": "idle",
}


class QuickshellMirror:
    def __init__(self, bus: "EventBus") -> None:
        from nexus.ui.quickshell_bridge import NexusUIBridge

        self.bridge = NexusUIBridge()
        self._q: queue.Queue[tuple[str, object]] = queue.Queue(maxsize=8)
        self._thread = threading.Thread(target=self._run, name="quickshell-mirror", daemon=True)
        self._unsubs = [bus.subscribe(EventType.STATE_CHANGED, self._on_state), bus.subscribe("voice.level", self._on_level)]
        self._thread.start()

    def _put(self, item: tuple[str, object]) -> None:
        try:
            self._q.put_nowait(item)
        except queue.Full:
            if item[0] == "state":  # never drop state changes; drop a level instead
                try:
                    self._q.get_nowait()
                except queue.Empty:
                    pass
                self._q.put_nowait(item)

    def _on_state(self, e: Event) -> None:
        self._put(("state", (_STATE_MAP.get(e.payload.get("state", "idle"), "idle"), e.payload.get("detail", ""))))

    def _on_level(self, e: Event) -> None:
        self._put(("level", float(e.payload.get("level", 0.0))))

    def _run(self) -> None:
        while True:
            kind, value = self._q.get()
            if kind == "stop":
                break
            try:
                if kind == "state":
                    state, detail = value  # type: ignore[misc]
                    if state == "idle":
                        self.bridge.sleep()
                    else:
                        self.bridge.wake()
                        self.bridge.set_state(state, str(detail)[:120])
                else:
                    self.bridge.set_level(value)
            except Exception as exc:
                log.debug("Quickshell overlay unreachable: %s", exc)

    def stop(self) -> None:
        for u in self._unsubs:
            u()
        self._q.put(("stop", None))
        self.bridge.close()
