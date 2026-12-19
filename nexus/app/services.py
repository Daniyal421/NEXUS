"""Dependency container handed to tools and frontends.

Optional subsystems are ``None`` when unavailable; tools check for them in
``available()`` so the model is never offered a capability that cannot work.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from nexus.ai.model_manager import ModelManager
    from nexus.ai.provider import InferenceProvider
    from nexus.automation.engine import AutomationEngine
    from nexus.core.config import NexusConfig
    from nexus.core.event_bus import EventBus
    from nexus.core.state import StateManager
    from nexus.core.tasks import TaskManager
    from nexus.desktop.applications import ApplicationIndex
    from nexus.desktop.browser import Browser
    from nexus.desktop.hyprland import Hyprland
    from nexus.desktop.kwin import KWin
    from nexus.memory.manager import MemoryManager
    from nexus.memory.store import Store
    from nexus.notifications.manager import NotificationManager
    from nexus.security.approval import ApprovalBroker
    from nexus.security.audit import AuditLog
    from nexus.security.policy import PolicyEngine
    from nexus.vision.perception import Perception
    from nexus.voice.stt import WhisperSTT


@dataclass(slots=True)
class Services:
    config: "NexusConfig"
    bus: "EventBus"
    state: "StateManager"
    policy: "PolicyEngine"
    approvals: "ApprovalBroker"
    audit: "AuditLog"
    store: "Store"
    provider: "InferenceProvider | None" = None
    models: "ModelManager | None" = None
    tasks: "TaskManager | None" = None
    memory: "MemoryManager | None" = None
    desktop: "Hyprland | KWin | None" = None  # the compositor backend for this session
    apps: "ApplicationIndex | None" = None
    notifications: "NotificationManager | None" = None
    automation: "AutomationEngine | None" = None
    perception: "Perception | None" = None
    stt: "WhisperSTT | None" = None
    browser: "Browser | None" = None
    extras: dict[str, Any] = field(default_factory=dict)

    @property
    def hyprland(self):  # older name, kept so plugins keep working
        return self.desktop

    @hyprland.setter
    def hyprland(self, value) -> None:
        self.desktop = value
