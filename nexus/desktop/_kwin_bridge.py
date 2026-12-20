"""The D-Bus object KWin scripts call back into (kept apart from kwin.py on purpose: dbus-fast
reads these annotations as D-Bus signatures, so no `from __future__ import annotations` and
no return annotation here)."""

from dbus_fast.service import ServiceInterface, method

BRIDGE_IFACE = "org.nexus.KWinBridge"


class Bridge(ServiceInterface):
    def __init__(self, on_result, on_event):
        super().__init__(BRIDGE_IFACE)
        self._on_result = on_result
        self._on_event = on_event

    @method()
    def Result(self, token: "s", payload: "s"):  # noqa: F821, N802
        self._on_result(token, payload)

    @method()
    def Event(self, name: "s", data: "s"):  # noqa: F821, N802
        self._on_event(name, data)
