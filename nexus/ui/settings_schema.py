"""Describes every config field for the generic settings UI.

Generated from the config dataclasses, so a setting cannot exist in the UI
without existing in the backend (and vice versa).
"""

from __future__ import annotations

import dataclasses
import typing
from typing import Any

from nexus.core.config import NexusConfig

PAGES: list[tuple[str, str, list[str]]] = [
    ("general", "General", ["general"]),
    ("voice", "Voice", ["voice", "voice.stt", "voice.tts", "voice.audio"]),
    ("wakeword", "Wake word", ["voice.wakeword"]),
    ("models", "AI models", ["ai"]),
    ("memory", "Memory", ["memory"]),
    ("vision", "Vision", ["vision"]),
    ("desktop", "Desktop automation", ["tools"]),
    ("browser", "Browser", ["browser"]),
    ("permissions", "Permissions", ["security"]),
    ("notifications", "Notifications", ["notifications", "automation"]),
    ("appearance", "Appearance", ["ui"]),
]

CHOICES: dict[str, list[str]] = {
    "general.log_level": ["DEBUG", "INFO", "WARNING", "ERROR"],
    "general.personality": ["default", "butler", "detailed", "concise", "femboy", "guy", "lively", "sophisticated"],
    "ui.mode": ["compact", "expanded"],
    "voice.audio.echo_cancel": "Echo cancellation (stops NEXUS hearing itself)",
    "ui.frontend": ["shell", "window"],
    "ui.shell_position": ["top-right", "top-left"],
    "ui.position": ["middle-left", "middle-right", "top-left", "bottom-left", "center"],
    "ui.graphics_api": ["auto", "vulkan", "opengl", "software"],
    "vision.capture_permission": ["ask", "allow", "deny"],
    "notifications.min_priority": ["low", "normal", "high", "critical"],
    "voice.wakeword.engine": ["keyword", "openwakeword"],
    "security.auto_approve_level": ["0", "1", "2"],
    "browser.email_service": ["gmail", "outlook", "mailto"],
}

RANGES: dict[str, tuple[float, float, float]] = {
    "ai.temperature": (0.0, 1.5, 0.05),
    "ai.top_p": (0.05, 1.0, 0.05),
    "voice.tts.speed": (0.5, 2.0, 0.05),
    "voice.tts.volume": (0.0, 1.5, 0.05),
    "voice.audio.vad_sensitivity": (0.0, 1.0, 0.05),
    "voice.wakeword.threshold": (0.0, 1.0, 0.05),
    "ui.opacity": (0.2, 1.0, 0.02),
    "memory.importance_threshold": (0.0, 1.0, 0.05),
}

# Settings that only take effect when the component restarts.
RESTART: set[str] = {
    "ai.base_url", "ai.timeout_seconds", "voice.stt.executable", "voice.stt.model_path", "voice.stt.threads",
    "voice.audio.input_device", "voice.audio.output_device", "voice.wakeword.engine", "voice.wakeword.model_path",
    "ui.graphics_api", "ui.frontend", "tools.plugin_paths", "browser.enabled", "browser.debugging_port", "security.allowed_roots", "general.log_level",
}

HIDDEN = {"version"}

LABELS = {
    "ai.model": "Chat model",
    "ui.frontend": "Front end (shell = top-bar capsule and sidebar)",
    "ui.shell_position": "Capsule position",
    "ai.fast_model": "Fast model (memory extraction)",
    "security.auto_approve_level": "Auto-approve up to risk level",
    "security.tool_overrides": "Per-tool policy (allow / ask / deny)",
    "voice.enabled": "Voice enabled (always listening)",
    "voice.wakeword.keyword": "Wake word",
    "voice.wakeword.enabled": "Wake word active (off = push-to-talk only)",
    "voice.wakeword.model_path": "openWakeWord model (engine = openwakeword)",
    "voice.wakeword.threshold": "openWakeWord threshold",
    "voice.followup_seconds": "Follow-up window (seconds, no wake word needed)",
    "voice.barge_in": "Interrupt by saying the wake word",
    "security.allowed_roots": "Folders tools may access",
    "browser.enabled": "Browser control (Zen)",
    "browser.debugging_port": "Remote-control port (localhost)",
    "browser.executable": "Browser command",
    "browser.launch_if_closed": "Start Zen when a task needs it",
    "browser.search_url": "Search URL ({query} = terms)",
    "browser.email_service": "Email service for drafts",
    "browser.max_page_chars": "Max page text read per page",
}


def _kind(hint: Any) -> str:
    origin = typing.get_origin(hint)
    if origin is list:
        return "list"
    if origin is dict:
        return "map"
    return {bool: "bool", int: "int", float: "float", str: "str"}.get(hint, "str")


def describe(config: NexusConfig, dynamic_choices: dict[str, list[str]] | None = None) -> list[dict[str, Any]]:
    choices = {**CHOICES, **(dynamic_choices or {})}

    def section(path: str) -> Any:
        obj = config
        for part in path.split("."):
            obj = getattr(obj, part)
        return obj

    pages = []
    for page_id, title, paths in PAGES:
        fields = []
        for path in paths:
            obj = section(path)
            hints = typing.get_type_hints(type(obj))
            for f in dataclasses.fields(obj):
                key = f"{path}.{f.name}"
                value = getattr(obj, f.name)
                if dataclasses.is_dataclass(value) or f.name in HIDDEN or f.metadata.get("runtime"):
                    continue
                kind = _kind(hints[f.name])
                entry: dict[str, Any] = {
                    "key": key,
                    "label": LABELS.get(key, f.name.replace("_", " ").capitalize()),
                    "group": path,
                    "kind": kind,
                    "value": str(value) if key == "security.auto_approve_level" else value,
                    "restart": key in RESTART,
                }
                if key in choices:
                    entry["kind"] = "choice"
                    entry["choices"] = choices[key]
                if key in RANGES:
                    entry["kind"] = "range"
                    entry["min"], entry["max"], entry["step"] = RANGES[key]
                if kind == "list":
                    entry["value"] = ", ".join(map(str, value))
                if kind == "map":
                    entry["value"] = ", ".join(f"{k}={v}" for k, v in value.items())
                fields.append(entry)
        pages.append({"id": page_id, "title": title, "fields": fields})
    return pages


def parse_value(config: NexusConfig, key: str, raw: Any) -> Any:
    """Convert a UI value back to the config field's type (validation happens on save)."""
    *parents, name = key.split(".")
    obj = config
    for part in parents:
        obj = getattr(obj, part)
    hint = typing.get_type_hints(type(obj))[name]
    kind = _kind(hint)
    if kind == "bool":
        return raw if isinstance(raw, bool) else str(raw).lower() in ("1", "true", "yes", "on")
    if kind == "int":
        return int(float(raw))
    if kind == "float":
        return float(raw)
    if kind == "list":
        return [p.strip() for p in str(raw).split(",") if p.strip()]
    if kind == "map":
        out = {}
        for pair in str(raw).split(","):
            if "=" in pair:
                k, v = pair.split("=", 1)
                out[k.strip()] = v.strip()
        return out
    return str(raw)


def nested(key: str, value: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    node = out
    parts = key.split(".")
    for p in parts[:-1]:
        node = node.setdefault(p, {})
    node[parts[-1]] = value
    return out


def apply_live(config: NexusConfig, key: str, value: Any) -> None:
    *parents, name = key.split(".")
    obj = config
    for part in parents:
        obj = getattr(obj, part)
    setattr(obj, name, value)
