"""Long-term memory: creation (explicit + automatic), hybrid retrieval, control.

Retrieval combines FTS5 keyword ranking with cosine similarity over local
embeddings (Ollama embedding model) when one is installed; without one it
falls back to keyword search only and reports that in diagnostics.
"""

from __future__ import annotations

from collections.abc import Callable

import json
import logging
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from nexus.ai.provider import ChatMessage, ProviderError, collect
from nexus.core.events import Event, EventType
from nexus.memory.store import Store
from nexus.security.secrets import contains_secret

if TYPE_CHECKING:
    from nexus.ai.model_manager import ModelManager
    from nexus.core.config import MemoryConfig
    from nexus.core.event_bus import EventBus

log = logging.getLogger("nexus.memory")

KINDS = ("fact", "preference", "project", "episode", "operational", "correction")

# "No, I meant…", "that's wrong", "not that one": the previous answer missed.
CORRECTION = re.compile(
    r"^\W*(?:(?:nexus|okay|ok|well|um+|uh+)\W+)*(?:no+\b|nope\b|nah\b|wrong\b|that'?s (?:not|wrong)|that is (?:not|wrong)|not that\b|"
    r"i (?:meant|said|asked)\b|i didn'?t (?:mean|say|ask)|you (?:misunderstood|got it wrong|misheard|heard wrong)|"
    r"actually,? i meant|incorrect\b)", re.I)

CORRECTION_PROMPT = """The assistant misunderstood the user and the user corrected it.
Write ONE short lesson (under 25 words) the assistant should remember so it gets requests like this right next time,
e.g. "When the user says 'the blue one' about browsers they mean Zen, not Firefox."
Only durable, reusable lessons about what the user means or wants. If it was a one-off slip (a mishearing, a typo) with
nothing to learn, output {"lesson": ""}. Never include passwords, keys or tokens.
Output JSON: {"lesson": "..."}"""


def is_correction(text: str) -> bool:
    return bool(CORRECTION.match(text))

EXTRACTION_PROMPT = """You decide what is worth remembering long-term about the USER from one exchange.
Remember only durable, reusable information: stated preferences, habits, tools/apps they use,
their projects and decisions, frequently used folders, facts about their setup.
Never remember: secrets, passwords, keys, tokens, one-off requests, small talk, things the assistant said,
or anything already obvious from the request itself. Also never remember: nicknames, pet names or
terms of endearment, flirting or joking, how the user talks or the tone they use, moods or feelings
of the moment, or status that changes (network, IP addresses, credits, battery, what's open or playing).
Reply with JSON only: {"memories": [{"content": "<third-person fact, e.g. 'User prefers Zen Browser'>",
"kind": "fact|preference|project", "project": "<project name or empty>", "importance": 0.0-1.0}]}
Return {"memories": []} when nothing qualifies (the usual case)."""


class MemoryError_(RuntimeError):
    pass


@dataclass(slots=True)
class Memory:
    id: int
    kind: str
    content: str
    project: str | None
    importance: float
    source: str
    pinned: bool
    created_at: str
    updated_at: str
    score: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in self.__slots__}  # type: ignore[attr-defined]


def _row(r: dict[str, Any], score: float = 0.0) -> Memory:
    return Memory(r["id"], r["kind"], r["content"], r.get("project"), float(r["importance"]), r["source"], bool(r["pinned"]), r["created_at"], r["updated_at"], score)


def _fts_query(text: str) -> str:
    words = [w for w in re.findall(r"[\w']+", text.lower()) if len(w) > 2][:12]
    return " OR ".join(f'"{w}"' for w in words)


_PERSONAL = re.compile(
    r"\b(i am|i'm|im|i was|i have|i've|i like|i love|i hate|i prefer|i don't like|i dont like|i want|i need|"
    r"i work|i live|i study|my|mine|call me|remember|don't forget|dont forget|from now on|always|never|usually|"
    r"we're|we are|our|birthday|favourite|favorite)\b",
    re.I,
)


def worth_extracting(user_text: str) -> bool:
    """Most turns are commands or chit-chat with nothing durable in them; only
    run the (GPU-sharing) extraction model when the user talks about themselves."""
    return bool(_PERSONAL.search(user_text))


class MemoryManager:
    def __init__(self, store: Store, config: "MemoryConfig", bus: "EventBus", models: "ModelManager | None" = None) -> None:
        self.store = store
        self.config = config
        self.bus = bus
        self.models = models
        self.embedding_model: str | None = None
        # Whose notes these are: cute and normal mode never see each other's.
        self.scope: Callable[[], str] = lambda: "normal"

    def follow_mode(self, services: Any) -> None:
        """Scope notes to whichever mode (cute | normal) is active right now."""
        self.scope = lambda: "cute" if services.config.modes.current == "cute" else "normal"

    async def start(self) -> None:
        if self.models is None:
            return
        configured = self.config.embedding_model
        self.embedding_model = configured or await self.models.embedding_model()
        if self.embedding_model:
            await self._backfill_vectors()
        log.info("Memory semantic search: %s", self.embedding_model or "off (no embedding model installed)")

    # ── embeddings ───────────────────────────────────────────────────────
    async def _embed(self, texts: list[str]) -> list[np.ndarray] | None:
        if not self.embedding_model or not self.models:
            return None
        try:
            cpu = bool(getattr(self.models.config, "embed_on_cpu", False))
            try:
                vectors = await self.models.provider.embed(self.embedding_model, texts, cpu=cpu)
            except TypeError:  # providers without the cpu option
                vectors = await self.models.provider.embed(self.embedding_model, texts)
        except ProviderError as exc:
            log.warning("Embedding failed: %s", exc)
            return None
        return [np.asarray(v, dtype=np.float32) for v in vectors]

    def _save_vector(self, memory_id: int, vector: np.ndarray) -> None:
        norm = np.linalg.norm(vector) or 1.0
        self.store.execute(
            "INSERT OR REPLACE INTO memory_vectors(memory_id, model, vector) VALUES (?,?,?)",
            (memory_id, self.embedding_model, (vector / norm).astype(np.float32).tobytes()),
        )

    async def _backfill_vectors(self) -> None:
        rows = await self.store.call(
            self.store.query,
            "SELECT m.id, m.content FROM memories m LEFT JOIN memory_vectors v ON v.memory_id=m.id AND v.model=? WHERE v.memory_id IS NULL LIMIT 500",
            (self.embedding_model,),
        )
        for i in range(0, len(rows), 32):
            batch = rows[i : i + 32]
            vectors = await self._embed([r["content"] for r in batch])
            if vectors is None:
                return
            for r, v in zip(batch, vectors):
                await self.store.call(self._save_vector, r["id"], v)

    # ── CRUD ─────────────────────────────────────────────────────────────
    async def add(self, content: str, *, kind: str = "fact", project: str | None = None, importance: float = 0.6, source: str = "user", pinned: bool = False) -> Memory:
        content = " ".join(content.split())
        if not content or len(content) > 1000:
            raise MemoryError_("memory must be 1–1000 characters")
        if contains_secret(content):
            raise MemoryError_("that looks like a secret (password, key or token); NEXUS does not store secrets")
        if kind not in KINDS:
            kind = "fact"
        duplicate = await self._near_duplicate(content)
        if duplicate:
            await self.store.call(self.store.execute, "UPDATE memories SET updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'), importance=max(importance, ?) WHERE id=?", (importance, duplicate.id))
            return duplicate
        cur = await self.store.call(
            self.store.execute,
            "INSERT INTO memories(kind, content, project, importance, source, pinned, persona) VALUES (?,?,?,?,?,?,?)",
            (kind, content, project or None, max(0.0, min(1.0, importance)), source, int(pinned), self.scope()),
        )
        memory_id = int(cur.lastrowid)
        vectors = await self._embed([content])
        if vectors:
            await self.store.call(self._save_vector, memory_id, vectors[0])
        memory = await self.get(memory_id)
        assert memory
        await self.bus.publish(Event(EventType.MEMORY_UPDATED, {"action": "added", "id": memory_id, "content": content, "source": source}))
        return memory

    async def _near_duplicate(self, content: str) -> Memory | None:
        hits = await self.search(content, limit=1, touch=False)
        if hits and hits[0].content.casefold() == content.casefold():
            return hits[0]
        if hits and hits[0].score > 0.93 and self.embedding_model:
            return hits[0]
        return None

    async def get(self, memory_id: int) -> Memory | None:
        row = await self.store.call(self.store.one, "SELECT * FROM memories WHERE id=? AND persona=?", (memory_id, self.scope()))
        return _row(row) if row else None

    async def update(self, memory_id: int, *, content: str | None = None, kind: str | None = None, project: str | None = None, importance: float | None = None, pinned: bool | None = None) -> Memory | None:
        current = await self.get(memory_id)
        if current is None:
            return None
        if content is not None:
            content = " ".join(content.split())
            if contains_secret(content):
                raise MemoryError_("that looks like a secret; not stored")
        await self.store.call(
            self.store.execute,
            "UPDATE memories SET content=?, kind=?, project=?, importance=?, pinned=?, updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=? AND persona=?",
            (content or current.content, kind if kind in KINDS else current.kind, project if project is not None else current.project,
             importance if importance is not None else current.importance, int(pinned if pinned is not None else current.pinned), memory_id, self.scope()),
        )
        if content:
            vectors = await self._embed([content])
            if vectors:
                await self.store.call(self._save_vector, memory_id, vectors[0])
        await self.bus.publish(Event(EventType.MEMORY_UPDATED, {"action": "updated", "id": memory_id}))
        return await self.get(memory_id)

    async def delete(self, memory_id: int) -> bool:
        cur = await self.store.call(self.store.execute, "DELETE FROM memories WHERE id=? AND persona=?", (memory_id, self.scope()))
        if cur.rowcount:
            await self.bus.publish(Event(EventType.MEMORY_UPDATED, {"action": "deleted", "id": memory_id}))
        return bool(cur.rowcount)

    async def list(self, *, kind: str | None = None, project: str | None = None, limit: int = 200) -> list[Memory]:
        sql, params = "SELECT * FROM memories WHERE persona=?", [self.scope()]
        if kind:
            sql += " AND kind=?"
            params.append(kind)
        if project:
            sql += " AND project=?"
            params.append(project)
        sql += " ORDER BY pinned DESC, updated_at DESC LIMIT ?"
        params.append(limit)
        return [_row(r) for r in await self.store.call(self.store.query, sql, tuple(params))]

    async def clear(self, kind: str | None = None) -> int:
        if kind:
            cur = await self.store.call(self.store.execute, "DELETE FROM memories WHERE kind=? AND persona=?", (kind, self.scope()))
        else:
            cur = await self.store.call(self.store.execute, "DELETE FROM memories WHERE persona=?", (self.scope(),))
        await self.bus.publish(Event(EventType.MEMORY_UPDATED, {"action": "cleared", "kind": kind}))
        return cur.rowcount

    async def export(self) -> str:
        rows = await self.store.call(self.store.query, "SELECT id, kind, content, project, importance, source, pinned, created_at, updated_at FROM memories WHERE persona=? ORDER BY id", (self.scope(),))
        return json.dumps({"version": 1, "memories": rows}, indent=2, ensure_ascii=False)

    # ── retrieval ────────────────────────────────────────────────────────
    async def search(self, query: str, *, limit: int | None = None, touch: bool = True) -> list[Memory]:
        limit = limit or self.config.retrieval_limit
        scores: dict[int, float] = {}
        fts = _fts_query(query)
        if fts:
            try:
                rows = await self.store.call(
                    self.store.query,
                    "SELECT f.rowid AS id, bm25(memories_fts) AS rank FROM memories_fts f JOIN memories m ON m.id = f.rowid "
                    "WHERE memories_fts MATCH ? AND m.persona = ? ORDER BY rank LIMIT 30",
                    (fts, self.scope()),
                )
            except Exception as exc:
                log.debug("FTS query failed: %s", exc)
                rows = []
            for i, r in enumerate(rows):
                scores[r["id"]] = max(scores.get(r["id"], 0.0), 0.75 - i * 0.02)

        vectors = await self._embed([query]) if query.strip() else None
        if vectors:
            q = vectors[0] / (np.linalg.norm(vectors[0]) or 1.0)
            rows = await self.store.call(self.store.query, "SELECT v.memory_id, v.vector FROM memory_vectors v JOIN memories m ON m.id = v.memory_id "
                                         "WHERE v.model=? AND m.persona=?", (self.embedding_model, self.scope()))
            if rows:
                matrix = np.vstack([np.frombuffer(r["vector"], dtype=np.float32) for r in rows])
                sims = matrix @ q.astype(np.float32)
                for r, sim in zip(rows, sims):
                    if sim > 0.45:
                        scores[r["memory_id"]] = max(scores.get(r["memory_id"], 0.0), float(sim))

        if not scores:
            return []
        ids = sorted(scores, key=scores.get, reverse=True)[: limit * 2]
        rows = await self.store.call(self.store.query, f"SELECT * FROM memories WHERE persona=? AND id IN ({','.join('?' * len(ids))})", (self.scope(), *ids))
        memories = [_row(r, scores[r["id"]] * (0.8 + 0.2 * float(r["importance"])) + (0.1 if r["pinned"] else 0)) for r in rows]
        memories.sort(key=lambda m: m.score, reverse=True)
        memories = memories[:limit]
        if touch and memories:
            await self.store.call(
                self.store.execute,
                f"UPDATE memories SET access_count=access_count+1, last_accessed=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id IN ({','.join('?' * len(memories))})",
                tuple(m.id for m in memories),
            )
        return memories

    async def context_for(self, query: str) -> list[str]:
        """Memory lines for the system prompt: pinned + relevant."""
        if not self.config.enabled:
            return []
        pinned = [_row(r) for r in await self.store.call(self.store.query, "SELECT * FROM memories WHERE pinned=1 AND persona=? ORDER BY updated_at DESC LIMIT 5", (self.scope(),))]
        relevant = await self.search(query)
        seen, out = set(), []
        for m in pinned + relevant:
            if m.id not in seen:
                seen.add(m.id)
                tag = f"[{m.kind}{': ' + m.project if m.project else ''}]"
                out.append(f"{tag} {m.content}")
        return out[: self.config.retrieval_limit + 3]

    # ── automatic creation ───────────────────────────────────────────────
    async def extract_from_turn(self, user_text: str, assistant_text: str) -> list[Memory]:
        """Ask the fast model whether the exchange contains durable user facts."""
        if not (self.config.enabled and self.config.auto_create and self.models):
            return []
        if len(user_text) < 12 or contains_secret(user_text) or not worth_extracting(user_text):
            return []
        model = self.models.config.fast_model or self.models.active
        # Same options as chat turns (context size, keep-alive) so the loaded model is reused as-is.
        same_model = model == self.models.active
        try:
            result = await collect(self.models.provider.stream_chat(
                model,
                [ChatMessage("system", EXTRACTION_PROMPT), ChatMessage("user", f"USER: {user_text}\nASSISTANT: {assistant_text[:600]}")],
                options=self.models.options(temperature=0.1, max_output_tokens=300, json_format=True)
                if same_model else self.models.options(temperature=0.1, max_output_tokens=300, json_format=True, keep_alive="2m"),
            ))
            items = json.loads(result.text).get("memories", [])
        except (ProviderError, json.JSONDecodeError, AttributeError) as exc:
            log.debug("Memory extraction skipped: %s", exc)
            return []
        created = []
        for item in items[:3] if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            try:
                importance = float(item.get("importance", 0))
            except (TypeError, ValueError):
                continue
            content = str(item.get("content", "")).strip()
            if importance < self.config.importance_threshold or len(content) < 8:
                continue
            try:
                created.append(await self.add(content, kind=str(item.get("kind", "fact")), project=str(item.get("project") or "") or None, importance=importance, source="auto"))
            except MemoryError_:
                continue
        return created

    async def learn_from_correction(self, request: str, answer: str, correction: str) -> Memory | None:
        """After "no, I meant…": save one reusable lesson, so the same mistake isn't repeated."""
        if not (self.config.enabled and self.config.auto_create and self.models):
            return None
        if not is_correction(correction) or any(contains_secret(x) for x in (request, correction)):
            return None
        try:
            result = await collect(self.models.provider.stream_chat(
                self.models.active,
                [ChatMessage("system", CORRECTION_PROMPT),
                 ChatMessage("user", f"USER ASKED: {request}\nASSISTANT DID: {answer[:400]}\nUSER CORRECTED: {correction}")],
                options=self.models.options(temperature=0.1, max_output_tokens=80, json_format=True),
            ))
            lesson = str(json.loads(result.text).get("lesson", "")).strip()
        except (ProviderError, json.JSONDecodeError, AttributeError) as exc:
            log.debug("Correction lesson skipped: %s", exc)
            return None
        if len(lesson) < 12:
            return None
        try:
            return await self.add(lesson, kind="correction", importance=0.85, source="auto")
        except MemoryError_:
            return None

    async def record_episode(self, summary: str, project: str | None = None) -> None:
        try:
            await self.add(summary, kind="episode", project=project, importance=0.4, source="auto")
        except MemoryError_:
            pass
