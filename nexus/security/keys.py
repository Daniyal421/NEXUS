"""API keys for optional services, kept out of config.toml, git and the logs.

Lookup order: the desktop keyring (``secret-tool``, service "nexus", account <name>), then the
private file ``~/.config/nexus/secrets/<name>.key`` (forced to 0600), then ``$NEXUS_<NAME>_KEY``.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

SECRETS_DIR = Path("~/.config/nexus/secrets")


def key_file(name: str) -> Path:
    return (SECRETS_DIR / f"{name}.key").expanduser()


def read_key(name: str) -> str:
    try:
        r = subprocess.run(["secret-tool", "lookup", "service", "nexus", "account", name],
                           capture_output=True, text=True, timeout=5)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    f = key_file(name)
    try:
        if f.is_file():
            if f.stat().st_mode & 0o077:
                f.chmod(0o600)
            key = f.read_text().strip()
            if key:
                return key
    except OSError:
        pass
    return os.environ.get(f"NEXUS_{name.upper().replace('-', '_')}_KEY", "").strip()


def has_key(name: str) -> bool:
    return bool(read_key(name))
