"""Approval categories: kinds of action that always need your OK, whatever a tool's usual risk level,
the auto-approve setting or a routine's pre-approval says.

The category is decided from the tool and its arguments by these rules, never by the model.
"""
from __future__ import annotations

import re
import shlex
from typing import Any

LABELS = {
    "delete": "deleting files",
    "send": "sending messages or information",
    "spend": "spending money",
    "install": "installing or removing software",
    "password": "entering a password",
    "system": "changing system settings",
    "privileged": "running privileged commands",
    "firewall": "changing firewall rules",
    "users": "managing users or permissions",
    "disk": "formatting or partitioning disks",
}

_DELETE_TOOLS = {"delete_path", "delete_routine", "clear_memory", "forget_memory", "memory_delete_item"}
_SEND_TOOLS = {"send_email", "phone", "whatsapp_send", "share_file"}
_SYSTEM_TOOLS = {"power_action", "bluetooth_power", "set_routine_enabled"}
_SPEND = re.compile(r"\b(buy|purchase|pay|checkout|check out|place order|order now|subscribe|donate|add funds|top up|confirm payment)\b", re.I)
_SEND = re.compile(r"\b(send|post|publish|tweet|reply|submit|share)\b", re.I)
_PASSWORD = re.compile(r"password|sign(?:s)? in|log(?:s)? in", re.I)

_PROGRAMS = {
    "delete": {"rm", "rmdir", "shred", "truncate", "unlink", "trash", "trash-put", "gio"},
    "install": {"pacman", "yay", "paru", "makepkg", "pip", "pipx", "uv", "npm", "cargo", "flatpak", "snap", "apt", "dnf", "brew"},
    "privileged": {"sudo", "pkexec", "doas", "su", "run0"},
    "firewall": {"ufw", "iptables", "ip6tables", "nft", "firewall-cmd"},
    "users": {"useradd", "userdel", "usermod", "passwd", "groupadd", "groupdel", "chown", "chmod", "chgrp", "visudo"},
    "disk": {"mkfs", "fdisk", "parted", "wipefs", "cryptsetup", "mkswap", "dd"},
    "system": {"systemctl", "reboot", "shutdown", "poweroff", "hostnamectl", "timedatectl", "localectl", "sysctl", "mount", "umount"},
}
_INSTALL_SUB = {"pacman": ("-S", "-R", "-U"), "pip": ("install", "uninstall"), "pipx": ("install", "uninstall"),
                "uv": ("add", "remove", "pip"), "npm": ("install", "i", "uninstall", "remove", "add"),
                "cargo": ("install", "uninstall"), "flatpak": ("install", "uninstall", "remove"), "snap": ("install", "remove"),
                "apt": ("install", "remove", "purge"), "dnf": ("install", "remove"), "brew": ("install", "uninstall")}


def _command(argv: list[str]) -> set[str]:
    out: set[str] = set()
    if not argv:
        return out
    prog = argv[0].rsplit("/", 1)[-1]
    rest = argv[1:]
    if prog in _PROGRAMS["privileged"]:
        out.add("privileged")
        out |= _command(rest)
        return out
    if prog.startswith("mkfs"):
        out.add("disk")
    for cat, progs in _PROGRAMS.items():
        if prog not in progs:
            continue
        if cat == "install":
            subs = _INSTALL_SUB.get(prog)
            if subs is None or any(a.startswith(subs) if prog == "pacman" else a in subs for a in rest[:2]):
                if not (prog == "pacman" and any(a.startswith(("-Ss", "-Si", "-Q")) for a in rest)):
                    out.add("install")
        elif cat == "system" and prog == "systemctl":
            if rest and rest[0] not in ("status", "is-active", "is-enabled", "list-units", "list-timers", "show", "cat") and "--user" not in rest:
                out.add("system")
        elif cat == "delete" and prog == "gio":
            if rest[:1] in (["trash"], ["remove"]):
                out.add("delete")
        else:
            out.add(cat)
    return out


def categorize(tool_name: str, args: dict[str, Any], reason: str = "", sends_out: bool = False) -> set[str]:
    cats: set[str] = set()
    if tool_name in _DELETE_TOOLS:
        cats.add("delete")
    harmless_phone = tool_name == "phone" and str(args.get("action", "")) in ("ring", "ping", "find", "status", "locate")
    if (tool_name in _SEND_TOOLS or sends_out) and not harmless_phone:
        cats.add("send")
    if tool_name in _SYSTEM_TOOLS:
        cats.add("system")
    if tool_name == "run_command":
        try:
            cats |= _command(shlex.split(str(args.get("command", ""))))
        except ValueError:
            pass
    if tool_name in ("browser_click", "click_on_screen", "mouse_click", "browser_press_key", "browser_type"):
        if _SPEND.search(reason):
            cats.add("spend")
        elif re.search(r"may send|send(?:s)? a message", reason, re.I) or (tool_name == "browser_click" and _SEND.search(reason) and "this may" in reason):
            cats.add("send")
        if tool_name == "browser_press_key" and _PASSWORD.search(reason):
            cats.add("password")
    return cats


def describe(cats: set[str]) -> str:
    return ", ".join(LABELS[c] for c in sorted(cats) if c in LABELS)
