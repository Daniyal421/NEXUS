"""What every desktop backend (Hyprland, KDE Plasma/KWin) shares: the window record, the
error type, and picking the backend for the session NEXUS is running in."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any


class DesktopError(RuntimeError):
    """A desktop action failed (or isn't possible on this desktop)."""


@dataclass(slots=True)
class Window:
    address: str
    title: str
    app_class: str
    workspace: str
    workspace_id: int
    pid: int
    floating: bool
    fullscreen: bool
    focus_history: int
    at: tuple[int, int]
    size: tuple[int, int]
    pinned: bool = False

    def to_dict(self) -> dict[str, Any]:
        # No address: tools take titles/app names, and ids only invite the model to
        # recite them. Only noteworthy flags are included.
        d: dict[str, Any] = {"title": self.title, "app": self.app_class, "workspace": self.workspace}
        if self.focus_history == 0:
            d["focused"] = True
        if self.floating:
            d["floating"] = True
        if self.fullscreen:
            d["fullscreen"] = True
        return d

    @classmethod
    def from_client(cls, c: dict[str, Any]) -> "Window":
        """From a Hyprland `clients` entry."""
        ws = c.get("workspace") or {}
        return cls(
            address=str(c.get("address", "")),
            title=str(c.get("title", "")),
            app_class=str(c.get("class") or c.get("initialClass") or ""),
            workspace=str(ws.get("name", ws.get("id", "?"))),
            workspace_id=int(ws.get("id", 0) or 0),
            pid=int(c.get("pid", 0) or 0),
            floating=bool(c.get("floating")),
            fullscreen=bool(c.get("fullscreen")),
            focus_history=int(c.get("focusHistoryID", 99)),
            at=tuple(c.get("at", (0, 0))),  # type: ignore[arg-type]
            size=tuple(c.get("size", (0, 0))),  # type: ignore[arg-type]
            pinned=bool(c.get("pinned")),
        )


def session_desktop(env: dict[str, str] | None = None) -> str:
    """"hyprland", "kde" or "" for the graphical session in `env` (default: ours)."""
    env = dict(os.environ if env is None else env)
    if env.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return "hyprland"
    current = ":".join(env.get(k, "") for k in ("XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP", "DESKTOP_SESSION")).lower()
    if "hyprland" in current:
        return "hyprland"
    if "kde" in current or "plasma" in current or env.get("KDE_FULL_SESSION"):
        return "kde"
    return ""


def make_desktop(kind: str = "auto"):
    """The backend for this session; Hyprland when nothing else is detected (its
    `available` is then simply False, as before)."""
    import sys

    kind = session_desktop() if kind in ("", "auto") else kind
    if kind == "macos" or (kind == "" and sys.platform == "darwin"):
        from nexus.desktop.macos import MacDesktop

        return MacDesktop()
    if kind == "kde":
        from nexus.desktop.kwin import KWin

        return KWin()
    from nexus.desktop.hyprland import Hyprland

    return Hyprland()
