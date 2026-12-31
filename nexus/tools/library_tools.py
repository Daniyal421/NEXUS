"""The Memory library from chat, voice and agents: search it, read an item, add a file or a note."""
from __future__ import annotations

from typing import Literal

from pydantic import Field

from nexus.security.policy import Assessment, RiskLevel
from nexus.tools.base import Tool, ToolArgs, ToolResult


def _lib(s):
    return s.extras.get("library")


class MemoryLibrary(Tool):
    name = "memory_library"
    description = ("The user's Memory library (files and notes they added: PDFs, documents, spreadsheets, images, notes). "
                   "'search' finds passages for a question, 'list' shows the items, 'read' gives one item's text by id, "
                   "'add_file' adds a file by path (PDF, DOCX, TXT, MD, CSV, XLSX, PNG, JPG), 'add_note' saves a note. "
                   "Cite item names when answering from it.")
    category = "memory"
    risk = RiskLevel.READ_ONLY
    keywords = ("my files", "my notes", "library", "uploaded", "my documents")

    class Args(ToolArgs):
        action: Literal["search", "list", "read", "add_file", "add_note"] = "search"
        query: str = Field("", max_length=500)
        id: int = 0
        path: str = Field("", max_length=600)
        text: str = Field("", max_length=20000, description="add_note: the note")
        title: str = Field("", max_length=200)

    def available(self, s):
        return (_lib(s) is not None, "the Memory library isn't running")

    def assess(self, args, s):
        if args.action == "add_file":
            s.policy.guard.resolve(args.path)
            return Assessment(RiskLevel.REVERSIBLE, "copies a file into the local Memory library")
        if args.action == "add_note":
            return Assessment(RiskLevel.REVERSIBLE, "saves a note to the Memory library")
        return Assessment(RiskLevel.READ_ONLY, "reads the Memory library")

    def describe(self, args):
        return {"search": f"search memory library for {args.query!r}", "list": "list memory library",
                "read": f"read memory item {args.id}", "add_file": f"add {args.path} to memory",
                "add_note": "save a note to memory"}[args.action]

    async def run(self, args, ctx):
        from nexus.memory.library import LibraryError

        lib = _lib(ctx.services)
        try:
            if args.action == "search":
                hits = await lib.retrieve(args.query, limit=5, min_score=0.2)
                if not hits:
                    return ToolResult.success("Nothing in the Memory library matches that")
                return ToolResult.success("\n\n".join(f"[{h.cite()}] (item {h.item_id})\n{h.text}" for h in hits),
                                          data={"items": sorted({h.title for h in hits})})
            if args.action == "list":
                items = await lib.list(args.query)
                return ToolResult.success("\n".join(
                    f"{i.id}: {i.title} ({i.kind}{', off' if not i.enabled else ''}{', ' + i.status if i.status != 'ready' else ''})"
                    + (f" #{' #'.join(i.tags)}" if i.tags else "") for i in items[:60]) or "The Memory library is empty")
            if args.action == "read":
                item = await lib.get(args.id)
                if item is None:
                    return ToolResult.failure(f"no item {args.id}")
                return ToolResult.success(f"{item.title}:\n" + await lib.text_of(args.id, 12000))
            if args.action == "add_file":
                item = await lib.add_file(ctx.services.policy.guard.resolve(args.path))
                return ToolResult.success(f"Added “{item.title}” to the Memory library; it's being indexed locally")
            item = await lib.add_note(args.text, title=args.title)
            return ToolResult.success(f"Saved the note “{item.title}”")
        except LibraryError as exc:
            return ToolResult.failure(str(exc))
