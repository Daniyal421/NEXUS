"""Answer cards: a table, a bar or line chart, or a quiz, shown in the NEXUS panel next to the reply.

The model fills in the data; the panel draws it. Cards live in the chat until it is cleared and are
never sent anywhere else.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from nexus.core.events import Event
from nexus.security.policy import RiskLevel
from nexus.tools.base import Tool, ToolArgs, ToolResult


class QuizQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=300)
    options: list[str] = Field(min_length=2, max_length=6)
    answer: int = Field(ge=0, le=5, description="index of the right option")
    explain: str = Field("", max_length=300)

    @model_validator(mode="after")
    def _answer_in_range(self):
        if self.answer >= len(self.options):
            raise ValueError("answer must be the index of one of the options")
        return self


class ShowCard(Tool):
    name = "show_card"
    description = ("Show a card in the user's NEXUS panel beside your reply: kind 'table' (columns + rows), 'bar' or "
                   "'line' chart (labels + values, optional unit), or 'quiz' (questions with options and the right "
                   "answer's index; the user can retry). Use when a table, chart or quiz is clearer than text: "
                   "'compare these phones', 'chart my screen time', 'quiz me on French verbs'. Then reply briefly.")
    category = "productivity"
    risk = RiskLevel.READ_ONLY
    keywords = ("table", "chart", "graph", "quiz", "compare", "comparing", "comparison", "plot")

    class Args(ToolArgs):
        kind: Literal["table", "bar", "line", "quiz"]
        title: str = Field("", max_length=120)
        columns: list[str] = Field(default_factory=list, max_length=8)
        rows: list[list[str | float | int]] = Field(default_factory=list, max_length=40)
        labels: list[str] = Field(default_factory=list, max_length=40)
        values: list[float] = Field(default_factory=list, max_length=40)
        unit: str = Field("", max_length=12)
        questions: list[QuizQuestion] = Field(default_factory=list, max_length=10)

        @model_validator(mode="after")
        def _shape(self):
            if self.kind == "table":
                if not self.columns or not self.rows:
                    raise ValueError("a table needs columns and rows")
                if any(len(r) != len(self.columns) for r in self.rows):
                    raise ValueError("every row needs one cell per column")
            elif self.kind in ("bar", "line"):
                if not self.values or len(self.labels) != len(self.values):
                    raise ValueError("a chart needs labels and values of the same length")
            elif not self.questions:
                raise ValueError("a quiz needs questions")
            return self

    def describe(self, args):
        return f"Showing a {args.kind} card" + (f": {args.title}" if args.title else "")

    async def run(self, args, ctx):
        card = {"kind": args.kind, "title": args.title}
        if args.kind == "table":
            card.update(columns=args.columns, rows=[[str(c) for c in r] for r in args.rows])
        elif args.kind in ("bar", "line"):
            card.update(labels=args.labels, values=args.values, unit=args.unit)
        else:
            card["questions"] = [q.model_dump() for q in args.questions]
        await ctx.services.bus.publish(Event("ui.card", card, source="cards"))
        what = {"table": f"a table ({len(args.rows)} rows)", "bar": "a bar chart", "line": "a line chart",
                "quiz": f"a {len(args.questions)}-question quiz"}[args.kind]
        return ToolResult.success(f"Showed {what} in the panel; don't repeat its contents, just add a short comment",
                                  {"shown": True})
