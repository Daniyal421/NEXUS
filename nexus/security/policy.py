"""Risk levels, the policy engine and the filesystem path guard.

The policy engine is the only component that decides whether a tool call runs.
It never consults the language model; the model's stated "reason" is shown to
the user but has no influence on the decision.
"""

from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass
from enum import IntEnum, StrEnum
from pathlib import Path

from nexus.core.config import SecurityConfig


class RiskLevel(IntEnum):
    READ_ONLY = 0
    REVERSIBLE = 1
    SENSITIVE = 2
    DESTRUCTIVE = 3

    @property
    def label(self) -> str:
        return {
            0: "read-only",
            1: "reversible change",
            2: "changes your session or files; may lose unsaved work",
            3: "destructive, privileged or sends data out — always confirmed",
        }[int(self)]


class Verdict(StrEnum):
    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


@dataclass(frozen=True, slots=True)
class Assessment:
    level: RiskLevel
    reason: str = ""


@dataclass(frozen=True, slots=True)
class Decision:
    verdict: Verdict
    level: RiskLevel
    reason: str


class PermissionDenied(PermissionError):
    pass


# Paths whose contents are credentials or keys. Reading needs level-3 approval;
# writing is always denied.
SENSITIVE_PATTERNS = (
    "*/.ssh/*", "*/.gnupg/*", "*/.password-store/*", "*/.local/share/keyrings/*",
    "*/.mozilla/*", "*/.zen/*", "*/.config/zen/*", "*/.config/chromium/*", "*/.config/google-chrome/*",
    "*.pem", "*.key", "*.keys", "*.p12", "*.pfx", "*id_rsa*", "*id_ed25519*",
    "*/.env", "*/.env.*", "*credentials*", "*secret*", "*/token.txt", "*/.netrc",
    "*/.git-credentials", "*/.docker/config.json", "*/.kube/config",
)


class PathGuard:
    def __init__(self, allowed_roots: list[str]) -> None:
        self.roots = [Path(os.path.expanduser(r)).resolve() for r in allowed_roots]

    def resolve(self, raw: str | os.PathLike[str], *, base: Path | None = None) -> Path:
        text = os.path.expanduser(str(raw).strip())
        if not text:
            raise PermissionDenied("empty path")
        if "\x00" in text:
            raise PermissionDenied("invalid path")
        path = Path(text)
        if not path.is_absolute():
            path = (base or Path.home()) / path
        # strict=False resolves symlinks and ".." for both existing and new paths.
        resolved = path.resolve(strict=False)
        if not any(resolved == root or root in resolved.parents for root in self.roots):
            raise PermissionDenied(
                f"{resolved} is outside the allowed locations ({', '.join(map(str, self.roots))})"
            )
        return resolved

    @staticmethod
    def is_sensitive(path: Path) -> bool:
        text = str(path)
        return any(fnmatch.fnmatch(text, pattern) for pattern in SENSITIVE_PATTERNS)


class PolicyEngine:
    def __init__(self, config: SecurityConfig, disabled_tools: list[str] | None = None) -> None:
        self.config = config
        self.disabled = set(disabled_tools or [])
        self.guard = PathGuard(config.allowed_roots)

    def decide(self, tool_name: str, assessment: Assessment) -> Decision:
        level = assessment.level
        reason = assessment.reason or level.label

        if tool_name in self.disabled:
            return Decision(Verdict.DENY, level, f"{tool_name} is disabled in settings")

        override = self.config.tool_overrides.get(tool_name, "").lower()
        if override == "deny":
            return Decision(Verdict.DENY, level, f"{tool_name} is blocked by policy")

        # Level 3 always asks, whatever the overrides or auto-approve level say.
        if level >= RiskLevel.DESTRUCTIVE:
            return Decision(Verdict.ASK, level, reason)
        if override == "ask":
            return Decision(Verdict.ASK, level, reason)
        if override == "allow" and level <= RiskLevel.SENSITIVE:
            return Decision(Verdict.ALLOW, level, f"{reason} (allowed by override)")
        if level <= self.config.auto_approve_level:
            return Decision(Verdict.ALLOW, level, reason)
        return Decision(Verdict.ASK, level, reason)
