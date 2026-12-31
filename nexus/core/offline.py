"""Offline mode (``[general] offline = true``): nothing leaves this machine.

Enforced in code, not left to the model: tools that need the internet aren't offered or run,
cloud models are refused, ElevenLabs gives way to the local voice, the WhatsApp bot and the
update check don't start, and Hugging Face downloads are switched off. Local models, local
voices, the Memory library, agents and the phone app (over your LAN or tailnet) keep working.
"""

from __future__ import annotations

import os

# tools whose whole job is reaching the internet (or another company's service)
ONLINE_TOOLS = frozenset({
    "search_web", "retrieve_webpage", "news_headlines", "get_weather", "set_location", "open_url",
    "browser_navigate", "browser_search", "play_song", "play_youtube", "queue_song", "send_email",
    "whatsapp_bot", "code_with_claude", "cloud_usage", "voice_credits",
})

_offline = False


def set_offline(value: bool) -> None:
    global _offline
    _offline = bool(value)
    if _offline:  # libraries that would otherwise fetch models or phone home
        for var in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_HUB_DISABLE_TELEMETRY"):
            os.environ[var] = "1"


def offline() -> bool:
    return _offline


def blocked(tool_name: str) -> bool:
    return _offline and tool_name in ONLINE_TOOLS


REASON = "offline mode is on (general.offline), so NEXUS doesn't use the internet"
