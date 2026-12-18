"""SQLite persistence for conversations, memories, tasks, notifications, routines.

One connection guarded by a lock; async callers use ``await store.call(fn)``
so the event loop never blocks on disk I/O. The schema is versioned through
``PRAGMA user_version`` and is compatible with the pre-restructure database
(its ``conversations``/``messages`` tables are reused as-is).
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

T = TypeVar("T")

SCHEMA_VERSION = 4

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL DEFAULT 'Conversation',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user','assistant','tool')),
    content TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id, id);

CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL DEFAULT 'fact',      -- fact | preference | project | episode | operational
    content TEXT NOT NULL,
    project TEXT,
    importance REAL NOT NULL DEFAULT 0.5,
    source TEXT NOT NULL DEFAULT 'user',    -- user | auto | tool
    pinned INTEGER NOT NULL DEFAULT 0,
    access_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    last_accessed TEXT,
    persona TEXT NOT NULL DEFAULT 'normal'  -- which mode's notes (cute | normal): never shared
);
CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    content, project, content='memories', content_rowid='id', tokenize='porter unicode61'
);
CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
    INSERT INTO memories_fts(rowid, content, project) VALUES (new.id, new.content, coalesce(new.project,''));
END;
CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, content, project) VALUES ('delete', old.id, old.content, coalesce(old.project,''));
END;
CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE OF content, project ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, content, project) VALUES ('delete', old.id, old.content, coalesce(old.project,''));
    INSERT INTO memories_fts(rowid, content, project) VALUES (new.id, new.content, coalesce(new.project,''));
END;
CREATE TABLE IF NOT EXISTS memory_vectors (
    memory_id INTEGER PRIMARY KEY REFERENCES memories(id) ON DELETE CASCADE,
    model TEXT NOT NULL,
    vector BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    goal TEXT NOT NULL,
    state TEXT NOT NULL,
    plan TEXT NOT NULL DEFAULT '[]',
    steps TEXT NOT NULL DEFAULT '[]',
    result TEXT,
    error TEXT,
    trace_id TEXT,
    conversation_id INTEGER,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS idx_tasks_state ON tasks(state, updated_at);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    priority TEXT NOT NULL DEFAULT 'normal',
    source TEXT NOT NULL DEFAULT 'nexus',
    delivered INTEGER NOT NULL DEFAULT 0,
    dismissed INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE TABLE IF NOT EXISTS activity (
    id INTEGER PRIMARY KEY,
    started_at REAL NOT NULL,
    ended_at REAL NOT NULL,
    app TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS activity_started ON activity(started_at);

CREATE TABLE IF NOT EXISTS routines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    definition TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_by TEXT NOT NULL DEFAULT 'user',
    last_run TEXT,
    next_run TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TABLE IF NOT EXISTS routine_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    routine_id INTEGER NOT NULL REFERENCES routines(id) ON DELETE CASCADE,
    started_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    ok INTEGER,
    detail TEXT
);
"""


class Store:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False, timeout=10)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        if str(path) != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL")
            try:
                self.path.chmod(0o600)
            except OSError:
                pass
        with self._lock, self._conn:
            self._conn.executescript(SCHEMA)
            self._split_memories_by_mode()
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_memories_persona ON memories(persona)")
            self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def _split_memories_by_mode(self) -> None:
        """v4: cute and normal mode keep separate notes. Notes from before the split are
        given to both modes as independent copies (vectors are rebuilt for the copies)."""
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(memories)")}
        if "persona" in cols:
            return
        self._conn.execute("ALTER TABLE memories ADD COLUMN persona TEXT NOT NULL DEFAULT 'normal'")
        self._conn.execute(
            "INSERT INTO memories(kind, content, project, importance, source, pinned, access_count, created_at, updated_at, last_accessed, persona) "
            "SELECT kind, content, project, importance, source, pinned, access_count, created_at, updated_at, last_accessed, 'cute' "
            "FROM memories WHERE persona='normal'")

    # ── plumbing ─────────────────────────────────────────────────────────
    def execute(self, sql: str, params: tuple | dict = ()) -> sqlite3.Cursor:
        with self._lock, self._conn:
            return self._conn.execute(sql, params)

    def query(self, sql: str, params: tuple | dict = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def one(self, sql: str, params: tuple | dict = ()) -> dict[str, Any] | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    async def call(self, fn: Callable[..., T], *args: Any, **kw: Any) -> T:
        return await asyncio.to_thread(fn, *args, **kw)

    def integrity(self) -> str:
        return self.one("PRAGMA quick_check")["quick_check"]  # type: ignore[index]

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ── conversations ────────────────────────────────────────────────────
    def create_conversation(self, title: str = "Conversation") -> int:
        return int(self.execute("INSERT INTO conversations(title) VALUES (?)", (title,)).lastrowid)

    def latest_conversation(self) -> int | None:
        row = self.one("SELECT id FROM conversations ORDER BY updated_at DESC, id DESC LIMIT 1")
        return int(row["id"]) if row else None

    def add_message(self, conversation_id: int, role: str, content: str) -> int:
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO messages(conversation_id, role, content) VALUES (?,?,?)", (conversation_id, role, content)
            )
            self._conn.execute(
                "UPDATE conversations SET updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?", (conversation_id,)
            )
            return int(cur.lastrowid)

    def recent_messages(self, conversation_id: int, limit: int) -> list[dict[str, Any]]:
        rows = self.query(
            "SELECT role, content, created_at FROM messages WHERE conversation_id=? AND role IN ('user','assistant') ORDER BY id DESC LIMIT ?",
            (conversation_id, limit),
        )
        return list(reversed(rows))

    def list_conversations(self, limit: int = 50) -> list[dict[str, Any]]:
        return self.query(
            """SELECT c.id, c.title, c.created_at, c.updated_at, COUNT(m.id) AS message_count
               FROM conversations c LEFT JOIN messages m ON m.conversation_id = c.id
               GROUP BY c.id ORDER BY c.updated_at DESC LIMIT ?""",
            (limit,),
        )

    def rename_conversation(self, conversation_id: int, title: str) -> None:
        self.execute("UPDATE conversations SET title=? WHERE id=?", (title[:120], conversation_id))

    def delete_conversation(self, conversation_id: int) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM messages WHERE conversation_id=?", (conversation_id,))
            self._conn.execute("DELETE FROM conversations WHERE id=?", (conversation_id,))

    def clear_conversations(self) -> int:
        with self._lock, self._conn:
            n = self._conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
            self._conn.execute("DELETE FROM messages")
            self._conn.execute("DELETE FROM conversations")
            return int(n)

    # ── JSON helpers ─────────────────────────────────────────────────────
    @staticmethod
    def dumps(value: Any) -> str:
        return json.dumps(value, default=str, ensure_ascii=False)

    @staticmethod
    def loads(text: str | None, default: Any = None) -> Any:
        if not text:
            return default
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return default
