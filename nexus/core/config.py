"""Layered, validated configuration.

Precedence (lowest → highest):
  1. Defaults declared in the dataclasses below (single source of truth).
  2. ``~/.config/nexus/config.toml`` (user file, written by the settings UI).
  3. ``NEXUS__SECTION__KEY=value`` environment variables.

Unknown keys are reported, not silently accepted; wrong types raise
:class:`ConfigError` with the offending dotted path.
"""

from __future__ import annotations

import dataclasses
import logging
import os
import tomllib
import types
import typing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nexus.core.paths import PROJECT_DIR, NexusPaths, resolve_paths

log = logging.getLogger("nexus.config")

CONFIG_VERSION = 1


class ConfigError(ValueError):
    pass


# ── Sections ──────────────────────────────────────────────────────────────


@dataclass(slots=True)
class GeneralConfig:
    assistant_name: str = "NEXUS"
    log_level: str = "INFO"
    personality: str = "default"


@dataclass(slots=True)
class AIConfig:
    provider: str = "ollama"
    base_url: str = "http://127.0.0.1:11434"
    model: str = "qwen3:1.7b"
    fast_model: str = "qwen3:0.6b"
    temperature: float = 0.6
    top_p: float = 0.95
    context_window: int = 8192
    max_output_tokens: int = 1024
    timeout_seconds: float = 120.0
    stream: bool = True
    think: bool = False
    keep_alive: str = "10m"
    system_prompt_extra: str = ""


@dataclass(slots=True)
class WakewordConfig:
    enabled: bool = True
    engine: str = "openwakeword"
    model_path: str = "package:hey_jarvis_v0.1.onnx"
    threshold: float = 0.5
    sample_rate: int = 16000
    chunk_size: int = 1280
    prefer_gpu: bool = False


@dataclass(slots=True)
class STTConfig:
    engine: str = "whisper.cpp"
    executable: str = "~/whisper.cpp/build/bin/whisper-cli"
    model_path: str = "~/whisper.cpp/models/ggml-base.en.bin"
    language: str = "en"
    threads: int = 6
    timeout_seconds: float = 60.0


@dataclass(slots=True)
class TTSConfig:
    enabled: bool = True
    engine: str = "piper"
    voice_path: str = ""
    speed: float = 1.0
    volume: float = 1.0


@dataclass(slots=True)
class AudioConfig:
    input_device: str = ""
    output_device: str = ""
    vad_sensitivity: float = 0.5
    max_utterance_seconds: float = 15.0


@dataclass(slots=True)
class VoiceConfig:
    enabled: bool = False
    wakeword: WakewordConfig = field(default_factory=WakewordConfig)
    stt: STTConfig = field(default_factory=STTConfig)
    tts: TTSConfig = field(default_factory=TTSConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)


@dataclass(slots=True)
class MemoryConfig:
    enabled: bool = True
    auto_create: bool = True
    history_messages: int = 24


@dataclass(slots=True)
class SecurityConfig:
    # Directories tools may read/write. "~" expands at use time.
    allowed_roots: list[str] = field(default_factory=lambda: ["~"])
    # Highest risk level that runs without asking (0 = read-only).
    auto_approve_level: int = 1
    command_timeout_seconds: float = 30.0
    max_output_bytes: int = 64_000


@dataclass(slots=True)
class NexusConfig:
    version: int = CONFIG_VERSION
    general: GeneralConfig = field(default_factory=GeneralConfig)
    ai: AIConfig = field(default_factory=AIConfig)
    voice: VoiceConfig = field(default_factory=VoiceConfig)
    memory: MemoryConfig = field(default_factory=MemoryConfig)
    security: SecurityConfig = field(default_factory=SecurityConfig)

    # Not loaded from TOML; attached by load_config().
    paths: NexusPaths = field(default_factory=resolve_paths, metadata={"runtime": True})

    # Backward-compatible accessors used by the pre-existing voice code.
    @property
    def project_dir(self) -> Path:
        return PROJECT_DIR

    @property
    def log_dir(self) -> Path:
        return self.paths.log_dir

    @property
    def data_dir(self) -> Path:
        return self.paths.data_dir

    def to_dict(self) -> dict[str, Any]:
        return _to_dict(self)


# ── Loading ───────────────────────────────────────────────────────────────


def _is_runtime(f: dataclasses.Field) -> bool:
    return bool(f.metadata.get("runtime"))


def _to_dict(obj: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for f in dataclasses.fields(obj):
        if _is_runtime(f):
            continue
        value = getattr(obj, f.name)
        out[f.name] = _to_dict(value) if dataclasses.is_dataclass(value) else value
    return out


def _coerce(value: Any, hint: Any, where: str) -> Any:
    origin = typing.get_origin(hint)

    if origin in (typing.Union, types.UnionType):
        options = typing.get_args(hint)
        if value is None and type(None) in options:
            return None
        for option in options:
            if option is type(None):
                continue
            try:
                return _coerce(value, option, where)
            except ConfigError:
                continue
        raise ConfigError(f"{where}: invalid value {value!r}")

    if origin is list:
        if not isinstance(value, list):
            raise ConfigError(f"{where}: expected a list, got {type(value).__name__}")
        (item_hint,) = typing.get_args(hint) or (Any,)
        return [_coerce(v, item_hint, f"{where}[{i}]") for i, v in enumerate(value)]

    if hint is bool:
        if isinstance(value, bool):
            return value
        raise ConfigError(f"{where}: expected true/false, got {value!r}")
    if hint is int:
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        raise ConfigError(f"{where}: expected an integer, got {value!r}")
    if hint is float:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        raise ConfigError(f"{where}: expected a number, got {value!r}")
    if hint is str:
        if isinstance(value, str):
            return value
        raise ConfigError(f"{where}: expected a string, got {value!r}")
    return value


def _apply(target: Any, raw: dict[str, Any], prefix: str = "") -> list[str]:
    """Merge ``raw`` into dataclass ``target`` in place; return unknown keys."""
    unknown: list[str] = []
    hints = typing.get_type_hints(type(target))
    fields = {f.name: f for f in dataclasses.fields(target) if not _is_runtime(f)}

    for key, value in raw.items():
        where = f"{prefix}{key}"
        if key not in fields:
            unknown.append(where)
            continue
        current = getattr(target, key)
        if dataclasses.is_dataclass(current):
            if not isinstance(value, dict):
                raise ConfigError(f"{where}: expected a table")
            unknown.extend(_apply(current, value, f"{where}."))
        else:
            setattr(target, key, _coerce(value, hints[key], where))
    return unknown


def _env_overrides(environ: typing.Mapping[str, str]) -> dict[str, Any]:
    """Turn ``NEXUS__AI__MODEL=llama3.2:3b`` into ``{"ai": {"model": ...}}``."""
    tree: dict[str, Any] = {}
    for name, text in environ.items():
        if not name.startswith("NEXUS__"):
            continue
        parts = [p.lower() for p in name[len("NEXUS__"):].split("__") if p]
        if not parts:
            continue
        try:
            value: Any = tomllib.loads(f"v = {text}")["v"]
        except tomllib.TOMLDecodeError:
            value = text  # bare strings need no quoting
        node = tree
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value
    return tree


def _validate(config: NexusConfig) -> None:
    ai = config.ai
    if not 0.0 <= ai.temperature <= 2.0:
        raise ConfigError("ai.temperature must be between 0 and 2")
    if not 0.0 < ai.top_p <= 1.0:
        raise ConfigError("ai.top_p must be in (0, 1]")
    if ai.context_window < 512 or ai.max_output_tokens < 1:
        raise ConfigError("ai.context_window must be ≥ 512 and max_output_tokens ≥ 1")
    ww = config.voice.wakeword
    if not 0.0 <= ww.threshold <= 1.0:
        raise ConfigError("voice.wakeword.threshold must be between 0 and 1")
    if ww.sample_rate <= 0 or ww.chunk_size <= 0:
        raise ConfigError("voice.wakeword sample_rate and chunk_size must be positive")
    if not 0 <= config.security.auto_approve_level <= 3:
        raise ConfigError("security.auto_approve_level must be 0–3")
    if config.general.log_level.upper() not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
        raise ConfigError("general.log_level must be DEBUG, INFO, WARNING or ERROR")


def _migrate(raw: dict[str, Any]) -> dict[str, Any]:
    """Upgrade older config files. Version 1 is the first versioned format."""
    version = raw.get("version", CONFIG_VERSION)
    if not isinstance(version, int) or version > CONFIG_VERSION:
        raise ConfigError(
            f"config version {version!r} is newer than this NEXUS ({CONFIG_VERSION})"
        )
    raw["version"] = CONFIG_VERSION
    return raw


def load_config(
    path: Path | None = None,
    *,
    environ: typing.Mapping[str, str] | None = None,
) -> NexusConfig:
    paths = resolve_paths()
    config = NexusConfig(paths=paths)
    config_file = path or paths.config_file

    if config_file.is_file():
        try:
            with config_file.open("rb") as stream:
                raw = tomllib.load(stream)
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"{config_file}: {exc}") from exc
        for key in _apply(config, _migrate(raw)):
            log.warning("Unknown config key ignored: %s (%s)", key, config_file)

    env = _env_overrides(os.environ if environ is None else environ)
    for key in _apply(config, env):
        log.warning("Unknown config override ignored: NEXUS__%s", key.replace(".", "__").upper())

    _validate(config)
    return config


def save_user_settings(updates: dict[str, Any], path: Path | None = None) -> NexusConfig:
    """Merge ``updates`` into the user config file and return the new config.

    Validates before writing, so an invalid setting never reaches disk.
    """
    import tomli_w

    config_file = path or resolve_paths().config_file
    existing: dict[str, Any] = {}
    if config_file.is_file():
        with config_file.open("rb") as stream:
            existing = tomllib.load(stream)

    def merge(base: dict[str, Any], new: dict[str, Any]) -> None:
        for key, value in new.items():
            if isinstance(value, dict) and isinstance(base.get(key), dict):
                merge(base[key], value)
            else:
                base[key] = value

    merge(existing, updates)
    existing["version"] = CONFIG_VERSION

    probe = NexusConfig()
    unknown = _apply(probe, existing)
    if unknown:
        raise ConfigError(f"Unknown setting(s): {', '.join(unknown)}")
    _validate(probe)

    config_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = config_file.with_suffix(".toml.tmp")
    tmp.write_text(tomli_w.dumps(existing), encoding="utf-8")
    tmp.replace(config_file)
    return load_config(config_file)


def dump_defaults() -> str:
    import tomli_w

    return tomli_w.dumps(NexusConfig().to_dict())
