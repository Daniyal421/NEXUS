"""Opt-in systemd *user* service. Never touches system units; always asks first."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

UNIT_NAME = "nexus.service"


def unit_text(python: str) -> str:
    return f"""[Unit]
Description=NEXUS local AI companion
Documentation=file://{Path(__file__).resolve().parents[2] / "README.md"}
PartOf=graphical-session.target
After=graphical-session.target pipewire.service ollama.service
Wants=pipewire.service

[Service]
Type=simple
ExecStart={python} -m nexus
Restart=on-failure
RestartSec=5
# Give up after repeated crashes instead of looping forever.
StartLimitIntervalSec=120
StartLimitBurst=4
Environment=PYTHONUNBUFFERED=1
# Hardening that does not interfere with desktop control.
NoNewPrivileges=yes
PrivateTmp=yes

[Install]
WantedBy=graphical-session.target
"""


def unit_path() -> Path:
    return Path.home() / ".config/systemd/user" / UNIT_NAME


def _ask(question: str) -> bool:
    if not sys.stdin.isatty():
        print("Refusing to change startup behaviour without an interactive confirmation.", file=sys.stderr)
        return False
    return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")


def install() -> int:
    if not shutil.which("systemctl"):
        print("systemctl not found.", file=sys.stderr)
        return 1
    path = unit_path()
    text = unit_text(sys.executable)
    print(f"This writes {path}:\n\n{text}")
    print("Then it runs: systemctl --user daemon-reload && systemctl --user enable --now nexus.service")
    print("NEXUS will start with your graphical session. Undo with `nexus --uninstall-service`.\n")
    if not _ask("Install and enable the user service?"):
        print("Nothing changed.")
        return 1
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
    r = subprocess.run(["systemctl", "--user", "enable", "--now", UNIT_NAME], check=False)
    return r.returncode


def uninstall() -> int:
    path = unit_path()
    if not path.exists():
        print("The NEXUS user service is not installed.")
        return 0
    if not _ask(f"Stop, disable and remove {path}?"):
        print("Nothing changed.")
        return 1
    subprocess.run(["systemctl", "--user", "disable", "--now", UNIT_NAME], check=False)
    path.unlink()
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
    print("Removed.")
    return 0
