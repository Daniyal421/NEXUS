"""Tool contract shared by built-in tools and plugins."""

from __future__ import annotations

import asyncio
import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar

from pydantic import BaseModel, ConfigDict

from nexus.security.policy import Assessment, RiskLevel

if TYPE_CHECKING:
    from nexus.app.services import Services


class NoArgs(BaseModel):
    # Tools without parameters ignore stray arguments small models sometimes add.
    model_config = ConfigDict(extra="ignore")


class ToolArgs(BaseModel):
    """Base for tool argument models: unknown fields are rejected."""

    # No str_strip_whitespace: file contents and edit snippets must stay byte-exact.
    model_config = ConfigDict(extra="forbid")


@dataclass(slots=True)
class ToolResult:
    ok: bool
    summary: str
    data: Any = None
    error: str | None = None

    @classmethod
    def success(cls, summary: str, data: Any = None) -> "ToolResult":
        return cls(True, summary, data)

    @classmethod
    def failure(cls, error: str, data: Any = None) -> "ToolResult":
        return cls(False, error, data, error)

    def for_model(self, limit: int = 6000) -> str:
        payload: dict[str, Any] = {"ok": self.ok, "summary": self.summary}
        if self.data is not None:
            payload["data"] = self.data
        text = json.dumps(payload, default=str, ensure_ascii=False)
        if len(text) > limit:
            text = text[:limit] + f'… [truncated {len(text) - limit} chars]"'
        return text


@dataclass(slots=True)
class ToolContext:
    services: "Services"
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    trace_id: str = ""
    task_id: str | None = None
    interactive: bool = True  # False for background automations (no approval prompts)
    # Tools the user approved when creating a routine; may run unattended (never level 3).
    preapproved: frozenset[str] = frozenset()
    # Set once this turn has read outside content (web, files, screen…): from then on, tools that
    # send data out always ask, so a page can't talk NEXUS into leaking something.
    tainted: bool = False


class Tool(ABC):
    name: ClassVar[str]
    description: ClassVar[str]
    category: ClassVar[str] = "general"
    Args: ClassVar[type[BaseModel]] = NoArgs
    risk: ClassVar[RiskLevel] = RiskLevel.READ_ONLY
    timeout: ClassVar[float] = 30.0
    sends_out: ClassVar[bool] = False  # sends data off the computer or to other people (email, messages…)
    keywords: ClassVar[tuple[str, ...]] = ()  # words that offer this tool even outside its category

    def available(self, services: "Services") -> tuple[bool, str]:
        """Whether this tool can work right now (dependency present, etc.)."""
        return True, ""

    def assess(self, args: BaseModel, services: "Services") -> Assessment:
        """Risk for this particular call. May raise the class level, never lower it."""
        return Assessment(self.risk, self.risk.label)

    async def refine(self, args: BaseModel, services: "Services", assessment: Assessment) -> Assessment:
        """Re-assess using live state (focused window, the element a click would hit).

        Runs after ``assess`` and before the policy decision. It may raise the
        level, never lower it (the executor enforces this), and may raise
        PermissionDenied to refuse outright.
        """
        return assessment

    def preview(self, args: BaseModel, services: "Services") -> str:
        """What will change, shown in the approval prompt (a unified diff for file edits). "" = none."""
        return ""

    def describe(self, args: BaseModel) -> str:
        """One human-readable line for approval prompts and the task log."""
        fields = args.model_dump(exclude_none=True)
        inner = ", ".join(f"{k}={v!r}" for k, v in fields.items())
        return f"{self.name}({inner})"

    @abstractmethod
    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult: ...

    def schema(self) -> dict[str, Any]:
        params = self.Args.model_json_schema()
        params.pop("title", None)
        for prop in params.get("properties", {}).values():
            prop.pop("title", None)
        params.setdefault("properties", {})
        params.setdefault("type", "object")
        return {
            "type": "function",
            "function": {"name": self.name, "description": self.description, "parameters": params},
        }
