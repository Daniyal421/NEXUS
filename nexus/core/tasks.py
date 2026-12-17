"""Persistent tasks with a validated state machine.

Every user request runs as a task. Its plan (declared by the model through
``update_plan``) and every tool step are recorded, so the UI can show what
NEXUS is doing and why, and interrupted tasks survive a restart.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any
from uuid import uuid4

from nexus.core.event_bus import EventBus
from nexus.core.events import Event
from nexus.memory.store import Store


class TaskState(StrEnum):
    CREATED = "created"
    PLANNING = "planning"
    AWAITING_APPROVAL = "awaiting_approval"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"  # was running when NEXUS stopped; resumable


TERMINAL = {TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED}
TRANSITIONS: dict[TaskState, set[TaskState]] = {
    TaskState.CREATED: {TaskState.PLANNING, TaskState.RUNNING, TaskState.CANCELLED, TaskState.FAILED},
    TaskState.PLANNING: {TaskState.RUNNING, TaskState.AWAITING_APPROVAL, TaskState.CANCELLED, TaskState.FAILED, TaskState.COMPLETED},
    TaskState.RUNNING: {TaskState.AWAITING_APPROVAL, TaskState.PAUSED, TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED, TaskState.INTERRUPTED, TaskState.PLANNING},
    TaskState.AWAITING_APPROVAL: {TaskState.RUNNING, TaskState.CANCELLED, TaskState.FAILED, TaskState.INTERRUPTED},
    TaskState.PAUSED: {TaskState.RUNNING, TaskState.CANCELLED},
    TaskState.INTERRUPTED: {TaskState.RUNNING, TaskState.CANCELLED, TaskState.FAILED},
    TaskState.COMPLETED: set(),
    TaskState.FAILED: set(),
    TaskState.CANCELLED: set(),
}


class InvalidTransition(ValueError):
    pass


@dataclass(slots=True)
class Task:
    id: str
    goal: str
    state: TaskState
    plan: list[dict[str, Any]] = field(default_factory=list)
    steps: list[dict[str, Any]] = field(default_factory=list)
    result: str | None = None
    error: str | None = None
    trace_id: str | None = None
    conversation_id: int | None = None
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "goal": self.goal, "state": self.state.value, "plan": self.plan,
            "steps": self.steps, "result": self.result, "error": self.error,
            "created_at": self.created_at, "updated_at": self.updated_at,
        }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class TaskManager:
    def __init__(self, store: Store, bus: EventBus) -> None:
        self.store = store
        self.bus = bus
        self._live: dict[str, Task] = {}
        self._lock = asyncio.Lock()

    def _row_to_task(self, r: dict[str, Any]) -> Task:
        return Task(
            id=r["id"], goal=r["goal"], state=TaskState(r["state"]),
            plan=Store.loads(r["plan"], []), steps=Store.loads(r["steps"], []),
            result=r["result"], error=r["error"], trace_id=r["trace_id"],
            conversation_id=r["conversation_id"], created_at=r["created_at"], updated_at=r["updated_at"],
        )

    async def _persist(self, t: Task) -> None:
        t.updated_at = _now()
        await self.store.call(
            self.store.execute,
            """INSERT INTO tasks(id, goal, state, plan, steps, result, error, trace_id, conversation_id, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET state=excluded.state, plan=excluded.plan, steps=excluded.steps,
                 result=excluded.result, error=excluded.error, updated_at=excluded.updated_at""",
            (t.id, t.goal, t.state.value, Store.dumps(t.plan), Store.dumps(t.steps), t.result, t.error,
             t.trace_id, t.conversation_id, t.created_at, t.updated_at),
        )
        await self.bus.publish(Event("task.updated", t.to_dict(), source="tasks"))

    async def create(self, goal: str, *, trace_id: str | None = None, conversation_id: int | None = None) -> Task:
        t = Task(id=uuid4().hex[:12], goal=goal[:500], state=TaskState.CREATED, trace_id=trace_id,
                 conversation_id=conversation_id, created_at=_now())
        self._live[t.id] = t
        await self._persist(t)
        return t

    def get_live(self, task_id: str) -> Task | None:
        return self._live.get(task_id)

    async def get(self, task_id: str) -> Task | None:
        if task_id in self._live:
            return self._live[task_id]
        row = await self.store.call(self.store.one, "SELECT * FROM tasks WHERE id=?", (task_id,))
        return self._row_to_task(row) if row else None

    async def set_state(self, task_id: str, state: TaskState | str, *, result: str | None = None, error: str | None = None) -> Task:
        async with self._lock:
            t = await self.get(task_id)
            if t is None:
                raise KeyError(task_id)
            new = TaskState(state)
            if new != t.state:
                if new not in TRANSITIONS[t.state]:
                    raise InvalidTransition(f"{t.state} → {new}")
                t.state = new
            if result is not None:
                t.result = result[:4000]
            if error is not None:
                t.error = error[:2000]
            if new in TERMINAL:
                self._live.pop(task_id, None)
            await self._persist(t)
            return t

    async def set_plan(self, task_id: str, steps: list[str], current: int | None = None, done: list[int] | None = None) -> Task:
        t = await self.get(task_id)
        if t is None:
            raise KeyError(task_id)
        done_set = set(done or [])
        t.plan = [
            {"step": s, "status": "done" if i in done_set else ("active" if i == current else "pending")}
            for i, s in enumerate(steps[:20])
        ]
        await self._persist(t)
        return t

    async def add_step(self, task_id: str, tool: str, summary: str, ok: bool | None, detail: str = "") -> None:
        t = await self.get(task_id)
        if t is None:
            return
        t.steps.append({"tool": tool, "summary": summary[:300], "ok": ok, "detail": detail[:500], "at": _now()})
        t.steps = t.steps[-50:]
        await self._persist(t)

    async def recent(self, limit: int = 30) -> list[Task]:
        rows = await self.store.call(self.store.query, "SELECT * FROM tasks ORDER BY updated_at DESC LIMIT ?", (limit,))
        return [self._live.get(r["id"]) or self._row_to_task(r) for r in rows]

    async def active(self) -> list[Task]:
        return list(self._live.values())

    async def mark_interrupted_on_startup(self) -> list[Task]:
        """Tasks left non-terminal by a previous run become INTERRUPTED (resumable)."""
        rows = await self.store.call(
            self.store.query,
            "SELECT * FROM tasks WHERE state IN ('created','planning','running','awaiting_approval','paused')",
        )
        out = []
        for r in rows:
            t = self._row_to_task(r)
            t.state = TaskState.INTERRUPTED
            t.error = "NEXUS stopped while this task was in progress"
            await self._persist(t)
            out.append(t)
        return out

    async def resumable(self) -> list[Task]:
        rows = await self.store.call(self.store.query, "SELECT * FROM tasks WHERE state='interrupted' ORDER BY updated_at DESC LIMIT 10")
        return [self._row_to_task(r) for r in rows]
