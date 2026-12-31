"""Cute / normal mode: switch the personality and voice together."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import TYPE_CHECKING

from nexus.core.events import Event

if TYPE_CHECKING:
    from nexus.app.services import Services

log = logging.getLogger("nexus.modes")

MODES = ("cute", "normal")

# Said on its own ("Nexus, normal mode", "switch back to cute mode please"): no model needed.
MODE_SWITCH = re.compile(
    r"^\W*(?:(?:ok(?:ay)?|nexus|hey|please|can you|could you)\W+)*"
    r"(?:(?:switch|go|change|turn|put yourself)\s+(?:back\s+)?(?:in)?to\s+|back to\s+|be\s+|use\s+)?"
    r"(?:(?P<normal>normal|regular|default|serious|professional)|(?P<cute>cute|femboy|fun|silly))"
    r"(?:\s+(?:mode|voice|personality|you|again))*(?:\W+(?:please|now|again|thanks|nexus))*\W*$", re.I)


def current(s: "Services") -> str:
    if not s.config.modes.cute_enabled:
        return "normal"
    m = s.config.modes.current
    if m in MODES:
        return m
    return "cute" if s.config.general.personality == s.config.modes.cute.personality else "normal"


def parse(text: str) -> str | None:
    m = MODE_SWITCH.match(text.strip())
    if not m:
        return None
    return "normal" if m.group("normal") else "cute"


async def switch(s: "Services", name: str) -> str:
    """Apply a preset now (prompt and voice read these live) and save it."""
    from nexus.core.config import save_user_settings

    if name == "toggle":
        name = "normal" if current(s) == "cute" else "cute"
    if name not in MODES:
        raise ValueError(f"unknown mode {name!r} (cute or normal)")
    if name == "cute" and not s.config.modes.cute_enabled:
        raise ValueError("cute mode is turned off (modes.cute_enabled = false in config.toml)")
    preset = getattr(s.config.modes, name)
    s.config.general.personality = preset.personality
    tts = s.config.voice.tts
    engine_changed = tts.engine != preset.engine
    tts.engine, tts.supertonic_voice, tts.kitten_voice = preset.engine, preset.supertonic_voice, preset.kitten_voice
    tts.kokoro_voice, tts.pitch, tts.speed = preset.kokoro_voice, preset.pitch, preset.speed
    tts.effect = preset.effect
    if preset.elevenlabs_voice_id:  # each mode can have its own ElevenLabs voice (read per sentence)
        tts.elevenlabs_voice_id = preset.elevenlabs_voice_id
    s.config.modes.current = name
    try:
        await asyncio.to_thread(save_user_settings, {
            "general": {"personality": preset.personality},
            "voice": {"tts": {"engine": preset.engine, "supertonic_voice": preset.supertonic_voice, "kitten_voice": preset.kitten_voice,
                              "kokoro_voice": preset.kokoro_voice, "pitch": preset.pitch, "speed": preset.speed, "effect": preset.effect,
                              **({"elevenlabs_voice_id": preset.elevenlabs_voice_id} if preset.elevenlabs_voice_id else {})}},
            "modes": {"current": name},
        }, s.config.paths.config_file)
    except Exception as exc:  # still switched for this session
        log.warning("Couldn't save the mode: %s", exc)
    log.info("Mode: %s (%s, %s)", name, preset.personality, preset.kokoro_voice)
    # a different speech engine needs the voice restarted (the runtime does that)
    await s.bus.publish(Event("assistant.mode", {"mode": name, "engine_changed": engine_changed}, source="modes"))
    return name


CONFIRM = {"cute": "Yay, cute mode's back~", "normal": "Okay, normal mode."}
