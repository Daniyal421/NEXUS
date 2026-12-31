"""Terminal command execution with independent risk classification."""

from __future__ import annotations

import os
import shlex
import shutil
from pathlib import Path

from pydantic import Field

from nexus.core import process
from nexus.security.policy import Assessment, PermissionDenied, RiskLevel
from nexus.tools.base import Tool, ToolArgs, ToolResult

PRIVILEGED = {"sudo", "su", "doas", "pkexec", "run0"}
# Commands that only read state (when used without dangerous options below).
READ_ONLY = {
    "ls", "cat", "head", "tail", "wc", "df", "du", "free", "uname", "uptime", "whoami", "id",
    "ps", "pgrep", "which", "file", "stat", "grep", "rg", "lsblk", "lscpu", "lsusb", "lspci",
    "nvidia-smi", "date", "pwd", "echo", "tree", "realpath", "basename", "dirname", "sort",
    "uniq", "cut", "diff", "md5sum", "sha256sum", "hostname", "nproc", "sensors", "pactl",
    "wpctl", "hyprctl", "printenv", "locale", "fc-list", "pip", "uv", "python", "python3",
    "node", "npm", "cargo", "rustc", "go", "java", "gcc", "ollama", "pacman", "journalctl",
    "systemctl", "git", "ip", "ss", "find", "tldr", "man",
}
# Sub-command / flag rules for READ_ONLY entries that can also write.
_READ_SUBCOMMANDS = {
    "git": {"status", "log", "diff", "show", "branch", "remote", "rev-parse", "describe", "shortlog", "blame", "ls-files", "tag"},
    "systemctl": {"status", "is-active", "is-enabled", "is-failed", "list-units", "list-timers", "show", "cat"},
    "pacman": {"-Q", "-Qi", "-Ql", "-Qs", "-Qe", "-Qm", "-Ss", "-Si", "-Qdt", "-Qu"},
    "pip": {"list", "show", "freeze", "--version"},
    "uv": {"--version", "pip"},
    "ollama": {"list", "ps", "show", "--version"},
    "npm": {"ls", "list", "--version", "-v", "outdated", "view"},
    "cargo": {"--version", "tree", "metadata"},
    "ip": {"a", "addr", "address", "route", "r", "link", "-brief", "-br", "-j", "-4", "-6"},
    "hyprctl": {"clients", "activewindow", "workspaces", "monitors", "version", "devices", "-j"},
    "python": {"--version", "-V"},
    "python3": {"--version", "-V"},
    "node": {"--version", "-v"},
    "go": {"version", "env"},
    "java": {"--version", "-version"},
    "gcc": {"--version"},
    "rustc": {"--version"},
    "pactl": {"list", "info", "get-sink-volume", "get-default-sink"},
    "wpctl": {"status", "get-volume", "inspect"},
}
DESTRUCTIVE = {
    "rm", "rmdir", "dd", "shred", "mkfs", "fdisk", "parted", "wipefs", "chmod", "chown", "chgrp",
    "kill", "pkill", "killall", "reboot", "shutdown", "poweroff", "halt", "iptables", "nft",
    "ufw", "firewall-cmd", "useradd", "userdel", "usermod", "passwd", "groupadd", "mount", "umount",
    "ssh", "scp", "rsync", "curl", "wget", "nc", "ncat", "socat", "crontab", "at", "truncate",
    "yay", "paru", "makepkg", "flatpak", "snap", "loginctl", "swapoff", "mkswap", "cryptsetup",
}
SHELLS = {"sh", "bash", "zsh", "fish", "dash", "env", "xargs", "eval", "exec", "nohup", "setsid", "timeout", "nice"}


def classify(argv: list[str]) -> Assessment:
    if not argv:
        raise PermissionDenied("empty command")
    prog = Path(argv[0]).name
    rest = argv[1:]
    if prog in PRIVILEGED:
        return Assessment(RiskLevel.DESTRUCTIVE, "runs with elevated privileges")
    if prog.startswith("mkfs") or prog in DESTRUCTIVE:
        return Assessment(RiskLevel.DESTRUCTIVE, f"{prog} can delete data, change the system or contact the network")
    if prog in SHELLS:
        return Assessment(RiskLevel.DESTRUCTIVE, f"{prog} can run arbitrary commands")
    if prog == "find" and any(a in ("-delete", "-exec", "-execdir", "-ok", "-fprint") for a in rest):
        return Assessment(RiskLevel.DESTRUCTIVE, "find with -delete/-exec")
    if prog == "pacman" and any(a.startswith(("-S", "-R", "-U")) and not a.startswith(("-Ss", "-Si")) for a in rest):
        return Assessment(RiskLevel.DESTRUCTIVE, "installs or removes system packages")
    if prog == "git" and rest and rest[0] in {"push", "reset", "clean", "checkout", "rebase", "filter-branch", "gc", "prune"}:
        return Assessment(RiskLevel.DESTRUCTIVE, f"git {rest[0]} can discard work or publish data")
    if prog == "systemctl" and rest and rest[0] not in _READ_SUBCOMMANDS["systemctl"] and "--user" not in rest:
        return Assessment(RiskLevel.DESTRUCTIVE, "changes system services")
    if prog in ("pip", "uv", "npm", "cargo") and rest and rest[0] in {"install", "uninstall", "remove", "add", "publish"}:
        return Assessment(RiskLevel.SENSITIVE, "installs or removes software")
    if prog in READ_ONLY:
        allowed = _READ_SUBCOMMANDS.get(prog)
        if allowed is None:
            if prog in ("python", "python3", "node", "journalctl", "find", "git") and not rest:
                return Assessment(RiskLevel.SENSITIVE, "interactive or unrestricted use")
            return Assessment(RiskLevel.READ_ONLY, "read-only command")
        if rest and (rest[0] in allowed or (prog == "pacman" and rest[0] in allowed)):
            if prog == "uv" and rest[:2] == ["pip", "install"]:
                return Assessment(RiskLevel.SENSITIVE, "installs software")
            return Assessment(RiskLevel.READ_ONLY, "read-only command")
    return Assessment(RiskLevel.SENSITIVE, "modifies state or runs a program")



def project_approved(argv: list[str], cwd: Path, approved: dict[str, list[str]]) -> bool:
    """argv starts with one of the commands listed for a project that contains cwd."""
    for root, commands in (approved or {}).items():
        base = Path(os.path.expanduser(root)).resolve()
        if cwd != base and base not in cwd.parents:
            continue
        for cmd in commands:
            want = shlex.split(cmd)
            if want and argv[: len(want)] == want:
                return True
    return False

def parse_command(command: str) -> list[str]:
    """Split into argv; refuse unquoted shell operators and substitutions.

    No shell is ever involved, so operators would not work anyway; refusing
    them tells the model to run one program at a time instead of failing
    in confusing ways.
    """
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|<>")
        lexer.whitespace_split = True
        tokens = list(lexer)
        argv = shlex.split(command)
    except ValueError as exc:
        raise PermissionDenied(f"cannot parse command: {exc}") from exc
    operator = any(t and set(t) <= set(";&|<>") for t in tokens)
    substitution = any(("$(" in t or "`" in t) for t in argv)
    if operator or substitution:
        raise PermissionDenied("shell operators (pipes, redirects, chaining, substitution) are not supported; run one program at a time")
    if not argv:
        raise PermissionDenied("empty command")
    # no shell runs the command, so expand ~ the way one would (cat ~/notes.txt)
    return [os.path.expanduser(a) if a == "~" or a.startswith("~/") else a for a in argv]


class RunCommand(Tool):
    name = "run_command"
    description = (
        "Run ONE program with arguments (no shell: no pipes, redirects, && or globs). "
        "Example: command='git status', cwd='~/NEXUS'. Read-only commands run immediately; others need approval."
    )
    category = "terminal"
    timeout = 310.0

    class Args(ToolArgs):
        command: str = Field(min_length=1, max_length=4000)
        cwd: str = "~"
        timeout_seconds: float = Field(30, ge=1, le=300)

    def assess(self, args, s):
        argv = parse_command(args.command)
        if not shutil.which(argv[0]) and not os.path.isfile(os.path.expanduser(argv[0])):
            raise PermissionDenied(f"program not found: {argv[0]}")
        cwd = s.policy.guard.resolve(args.cwd)
        verdict = classify(argv)
        if verdict.level == RiskLevel.SENSITIVE and project_approved(argv, cwd, s.config.coding.project_commands):
            return Assessment(RiskLevel.REVERSIBLE, "a build/test command you approved for this project")
        return verdict

    def describe(self, args):
        return f"$ {args.command}   (in {args.cwd})"

    async def run(self, args, ctx):
        s = ctx.services
        argv = parse_command(args.command)
        cwd = s.policy.guard.resolve(args.cwd)
        if not cwd.is_dir():
            return ToolResult.failure(f"working directory {cwd} does not exist")
        timeout = min(args.timeout_seconds, s.config.security.command_timeout_seconds * 10)
        try:
            r = await process.run(argv, cwd=cwd, timeout=timeout, max_output=s.config.security.max_output_bytes)
        except FileNotFoundError:
            return ToolResult.failure(f"no such program or script: {argv[0]} (in {cwd}); check the name/path first")
        except PermissionError:
            return ToolResult.failure(f"{argv[0]} isn't executable (permission denied)")
        data = {"exit_code": r.returncode, "stdout": r.stdout[-12000:], "stderr": r.stderr[-4000:]}
        if r.timed_out:
            return ToolResult.failure(f"timed out after {timeout:.0f}s", data)
        note = " (output truncated)" if r.truncated else ""
        if r.returncode != 0:
            return ToolResult(False, f"exit code {r.returncode}{note}", data, f"exit code {r.returncode}")
        return ToolResult.success(f"exit code 0{note}", data)
