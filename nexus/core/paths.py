"""XDG base-directory resolution. Source code and user data never mix."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

APP = "nexus"

# Repository root (…/NEXUS). Only used to locate bundled resources and the
# pre-XDG data directory for one-time migration.
PROJECT_DIR = Path(__file__).resolve().parents[2]


def _xdg(var: str, fallback: str) -> Path:
    value = os.environ.get(var, "").strip()
    base = Path(value) if value and Path(value).is_absolute() else Path.home() / fallback
    return base / APP


@dataclass(frozen=True, slots=True)
class NexusPaths:
    config_dir: Path
    data_dir: Path
    cache_dir: Path
    state_dir: Path

    @property
    def config_file(self) -> Path:
        return self.config_dir / "config.toml"

    @property
    def log_dir(self) -> Path:
        return self.state_dir / "logs"

    @property
    def database(self) -> Path:
        return self.data_dir / "nexus.db"

    @property
    def audit_log(self) -> Path:
        return self.state_dir / "audit.jsonl"

    def ensure(self) -> None:
        for directory in (
            self.config_dir,
            self.data_dir,
            self.cache_dir,
            self.state_dir,
            self.log_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)


def resolve_paths() -> NexusPaths:
    return NexusPaths(
        config_dir=_xdg("XDG_CONFIG_HOME", ".config"),
        data_dir=_xdg("XDG_DATA_HOME", ".local/share"),
        cache_dir=_xdg("XDG_CACHE_HOME", ".cache"),
        state_dir=_xdg("XDG_STATE_HOME", ".local/state"),
    )


def runtime_dir() -> Path:
    """Private per-user runtime directory: $XDG_RUNTIME_DIR/nexus (mode 0700)."""
    value = os.environ.get("XDG_RUNTIME_DIR")
    base = Path(value) if value and Path(value).is_dir() else Path(f"/tmp/nexus-{os.getuid()}")
    path = base / "nexus" if base.name != f"nexus-{os.getuid()}" else base
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.stat().st_uid != os.getuid():
        raise PermissionError(f"{path} is owned by another user")
    path.chmod(0o700)
    return path
