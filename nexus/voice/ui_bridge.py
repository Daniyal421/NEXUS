
import json
import logging
import os
import socket
import time

log = logging.getLogger(__name__)


class NexusUIBridge:
    """Persistent, low-latency connection to the NEXUS Quickshell UI."""

    def __init__(self):
        runtime_dir = os.environ.get("XDG_RUNTIME_DIR", "/run/user/1000")
        self.path = os.path.join(runtime_dir, "nexus-ui.sock")
        self._socket = None
        self._last_level = None
        self._last_level_time = 0.0

    def _disconnect(self):
        sock = self._socket
        self._socket = None

        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    def _connect(self):
        if self._socket is not None:
            return True

        deadline = time.monotonic() + 2.0

        while time.monotonic() < deadline:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.settimeout(0.5)

            try:
                sock.connect(self.path)
                sock.settimeout(0.2)
                self._socket = sock
                log.info("Connected to NEXUS UI socket.")
                return True
            except OSError:
                sock.close()
                time.sleep(0.05)

        log.warning("NEXUS UI socket unavailable: %s", self.path)
        return False

    def _send(self, packet):
        message = (
            json.dumps(packet, separators=(",", ":")) + "\n"
        ).encode("utf-8")

        for attempt in range(2):
            if not self._connect():
                return False

            try:
                self._socket.sendall(message)
                return True
            except OSError:
                self._disconnect()

                if attempt == 0:
                    continue

        return False

    def wake(self):
        return self._send({"type": "wake"})

    def sleep(self):
        self._last_level = 0.0
        return self._send({"type": "sleep"})

    def set_state(self, state, detail=""):
        allowed = {
            "idle", "listening", "thinking",
            "executing", "speaking",
        }

        if state not in allowed:
            raise ValueError(f"Invalid UI state: {state}")

        return self._send({
            "type": "state",
            "state": state,
            "detail": detail,
        })

    def set_level(self, level):
        level = max(0.0, min(1.0, float(level)))

        # Ignore insignificant noise so the UI doesn't redraw needlessly.
        now = time.monotonic()
        if (
            self._last_level is not None
            and abs(level - self._last_level) < 0.025
            and now - self._last_level_time < 0.12
        ):
            return True

        self._last_level = level
        self._last_level_time = now

        return self._send({
            "type": "level",
            "value": level,
        })

    def close(self):
        self._disconnect()
