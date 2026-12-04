"""Contextual memory service (Mission 005).

``MemoryStore`` (Mission 001) already guarantees the hard parts: provenance,
epistemic status, supersede chains, conflict rows, erasure. This module adds the
*cognitive* layer on top of it:

* memory kinds with lifecycles -- episodic (what happened), semantic (what is
  generally true), procedural (how a task was done successfully), project (where
  a body of work stands) and preference;
* retrieval that combines lexical relevance, recency, importance, entities,
  project scope and (optionally) local embeddings -- and works with no
  embeddings at all;
* consolidation and de-duplication that keeps history instead of overwriting;
* links between memories and entity indexes;
* project continuation briefs that planners and the pipeline actually consume;
* transparency: inspect, related, stats, archive, forget.

Embeddings are optional. The built-in :class:`HashEmbedding` is *lexical feature
hashing*, not a neural model; it is labelled as such everywhere it appears. A
local Ollama embedding endpoint can be used when it is genuinely reachable.
"""
from __future__ import annotations

import array
import hashlib
import json
import math
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Iterable, Protocol, Sequence

from . import egress
from .contracts import Confidence, EpistemicStatus, MemoryKind, MemoryQuery, MemoryStatus, Sensitivity
from .memory import SENSITIVITY_ORDER, MemoryError_, WriteResult
from .util import bounded, new_id, normalise_key, parse_iso, to_iso

EMBEDDING_DIM = 256
_STOP = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with", "is", "are",
    "was", "were", "be", "been", "it", "this", "that", "these", "those", "i", "we",
    "you", "my", "our", "as", "at", "by", "from", "but", "not", "no", "yes", "do",
}
_TOKEN = re.compile(r"[a-z0-9][a-z0-9_\-]{1,}")
_CAPITALISED = re.compile(r"\b([A-Z][A-Za-z0-9_\-]{2,})\b")


def _tokens(text: str) -> list[str]:
    return [t for t in _TOKEN.findall((text or "").lower()) if t not in _STOP]


def _normalise(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip().lower()).rstrip(".")


class EmbeddingBackend(Protocol):
    name: str
    dim: int

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class HashEmbedding:
    """Deterministic lexical feature hashing (unigrams + bigrams).

    This is *not* a semantic model: it captures token overlap, nothing more. It is
    used only when no real embedding model is configured, and reports itself as
    such.
    """

    name = "hash-ngram-v1"
    kind = "lexical-feature-hashing"

    def __init__(self, dim: int = EMBEDDING_DIM):
        self.dim = dim

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for text in texts:
            tokens = _tokens(text)
            vector = [0.0] * self.dim
            for token in tokens:
                digest = hashlib.sha256(token.encode("utf-8")).digest()
                index = int.from_bytes(digest[:4], "big") % self.dim
                vector[index] += 1.0 if digest[4] % 2 else -1.0
            for left, right in zip(tokens, tokens[1:]):
                digest = hashlib.sha256(f"{left}_{right}".encode("utf-8")).digest()
                index = int.from_bytes(digest[:4], "big") % self.dim
                vector[index] += 0.5 if digest[4] % 2 else -0.5
            norm = math.sqrt(sum(v * v for v in vector)) or 1.0
            out.append([v / norm for v in vector])
        return out

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "dim": self.dim, "kind": self.kind,
                "note": "lexical feature hashing over tokens and bigrams; not a neural embedding"}


class OllamaEmbedding:
    """A real local embedding endpoint (``POST /api/embeddings``); failures are reported."""

    kind = "local-model"

    def __init__(self, model: str, base_url: str = "http://127.0.0.1:11434", dim: int = 0,
                 timeout: float = 5.0):
        self.model = model
        self.name = f"ollama:{model}"
        self.base_url = base_url.rstrip("/")
        self.dim = dim
        self.timeout = timeout
        self.last_error: str | None = None

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            body = json.dumps({"model": self.model, "prompt": text}).encode("utf-8")
            request = urllib.request.Request(self.base_url + "/api/embeddings", data=body,
                                             headers={"Content-Type": "application/json"},
                                             method="POST")
            try:
                with egress.GUARD.declare("local_model", "127.0.0.1", 11434):
                    with urllib.request.urlopen(request, timeout=self.timeout) as response:
                        payload = json.loads(response.read(4 * 1024 * 1024).decode("utf-8"))
                vector = [float(v) for v in payload["embedding"]]
            except (urllib.error.URLError, OSError, KeyError, ValueError, TypeError) as exc:
                self.last_error = f"{type(exc).__name__}: {bounded(str(exc), 120)}"
                raise MemoryError_(f"embedding backend {self.name} failed: {self.last_error}") from None
            self.dim = self.dim or len(vector)
            vectors.append(vector)
        return vectors


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return 0.0 if not na or not nb else dot / (na * nb)


def _pack(vector: Sequence[float]) -> bytes:
    return array.array("f", list(vector)).tobytes()


def _unpack(blob: bytes) -> list[float]:
    values = array.array("f")
    values.frombytes(blob)
    return list(values)


@dataclass
class RetrievalQuery:
    text: str = ""
    limit: int = 6
    project_id: int | None = None
    kinds: tuple[str, ...] = ()
    category: str | None = None
    entities: tuple[str, ...] = ()
    min_importance: float = 0.0
    recency_days: float | None = None
    max_sensitivity: str = Sensitivity.SENSITIVE.value
    include_inactive: bool = False
    strategy: str = "hybrid"      # hybrid | lexical | recent | important | entity

    def __post_init__(self) -> None:
        if not 1 <= self.limit <= 50:
            raise ValueError("RetrievalQuery.limit must be within 1-50")
        if self.strategy not in {"hybrid", "lexical", "recent", "important", "entity"}:
            raise ValueError(f"Unknown retrieval strategy: {self.strategy}")
        if any(k not in {k.value for k in MemoryKind} for k in self.kinds):
            raise ValueError("Unknown memory kind in query")


@dataclass
class RetrievalHit:
    item: dict[str, Any]
    score: float
    components: dict[str, float] = field(default_factory=dict)
    matched_by: tuple[str, ...] = ()

    @property
    def id(self) -> int:
        return int(self.item["id"])

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.id, "kind": self.item["kind"], "category": self.item["category"],
                "key": self.item["key"], "value": bounded(self.item["value"], 300),
                "epistemic": self.item["epistemic"], "confidence": self.item["confidence"],
                "source": self.item["source"], "importance": self.item["importance"],
                "status": self.item["status"], "score": round(self.score, 4),
                "components": {k: round(v, 4) for k, v in self.components.items()},
                "matched_by": list(self.matched_by)}


@dataclass
class RetrievalResult:
    hits: list[RetrievalHit]
    strategy: str
    candidates: int
    timing_ms: float
    embedding: str | None = None
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"strategy": self.strategy, "candidates": self.candidates,
                "timing_ms": round(self.timing_ms, 2), "embedding": self.embedding,
                "notes": self.notes, "hits": [h.as_dict() for h in self.hits]}


class RecallService:
    """Lifecycle, retrieval and transparency for contextual memory."""

    def __init__(self, store: Any, *, embeddings: EmbeddingBackend | None = None,
                 embed_by_default: bool = True, clock: Any = None):
        self.store = store
        self.memory = store.memory
        self.embeddings = embeddings
        self.embed_by_default = bool(embed_by_default and embeddings is not None)
        self.clock = clock or store.now
        self.last_embedding_error: str | None = None

    # ================================================================ lifecycle
    def remember(self, value: str, *, key: str | None = None, category: str = "general",
                 kind: str = MemoryKind.FACT.value, source: str = "user",
                 importance: float = 0.5, project_id: int | None = None,
                 goal_id: int | None = None, epistemic: str | None = None,
                 confidence: str | None = None, sensitivity: str = Sensitivity.NORMAL.value,
                 volatility: str = "stable", correction: bool = False,
                 session_id: str | None = None, source_event_id: int | None = None,
                 conn: Any = None) -> WriteResult:
        if not 0.0 <= importance <= 1.0:
            raise MemoryError_("importance must be within 0-1")
        result = self.memory.remember(
            value, key=key, category=category, kind=kind, source=source, epistemic=epistemic,
            confidence=confidence, sensitivity=sensitivity, project_id=project_id,
            goal_id=goal_id, volatility=volatility, correction=correction,
            session_id=session_id, source_event_id=source_event_id, conn=conn)
        item_id = int(result.item["id"])
        self._set_meta(item_id, importance=importance, value=result.item["value"],
                       category=result.item["category"], key=result.item["key"])
        self._index_entities(item_id, f"{result.item.get('key') or ''} {result.item['value']}")
        self._maybe_embed(item_id, f"{result.item.get('key') or ''} {result.item['value']}")
        return result

    def _set_meta(self, item_id: int, *, importance: float, value: str,
                  category: str, key: str | None) -> None:
        dedupe = hashlib.sha256(
            f"{category}|{normalise_key(key) if key else ''}|{_normalise(value)}".encode()).hexdigest()[:32]
        try:
            with self.store.write() as db:
                db.execute("UPDATE memory_items SET importance=?, dedupe_key=? WHERE id=?",
                           (float(importance), dedupe, item_id))
        except Exception:  # noqa: BLE001 - metadata must not break a write
            pass

    def record_episode(self, summary: str, *, session_id: str | None = None,
                       project_id: int | None = None, outcome: str = "",
                       importance: float = 0.4, source_event_id: int | None = None,
                       category: str = "episodes") -> WriteResult:
        text = bounded(summary.strip(), 800)
        stamp = to_iso(self.clock())
        return self.remember(text, key=f"episode:{stamp}:{new_id('e')[:6]}", category=category,
                             kind=MemoryKind.EPISODIC.value, source="jarvis",
                             importance=importance, project_id=project_id,
                             session_id=session_id, source_event_id=source_event_id,
                             volatility="stable")

    def record_procedure(self, name: str, steps: Sequence[str], *, trigger: str = "",
                         success: bool = True, project_id: int | None = None,
                         importance: float = 0.6, session_id: str | None = None) -> WriteResult:
        cleaned = [bounded(str(s), 120) for s in steps if str(s).strip()]
        if not cleaned:
            raise MemoryError_("A procedure needs at least one step")
        value = ("When asked to " + bounded(trigger or name, 160) + ", a successful approach was: "
                 + " -> ".join(cleaned))
        return self.remember(value, key=f"procedure:{normalise_key(name) or 'task'}",
                             category="procedures", kind=MemoryKind.PROCEDURE.value, source="jarvis",
                             importance=importance if success else max(0.2, importance - 0.2),
                             project_id=project_id, session_id=session_id, volatility="changing")

    def record_project(self, name: str, summary: str, *, project_id: int | None = None,
                       status: str = "active", importance: float = 0.75) -> WriteResult:
        value = f"Project {bounded(name, 80)} ({status}): {bounded(summary, 600)}"
        return self.remember(value, key=f"project:{normalise_key(name) or 'unnamed'}",
                             category="projects", kind=MemoryKind.PROJECT.value, source="jarvis",
                             importance=importance, project_id=project_id, volatility="changing")

    def archive(self, item_id: int, *, reason: str = "archived") -> dict[str, Any]:
        with self.store.write() as db:
            row = db.execute("SELECT id, status FROM memory_items WHERE id=?", (item_id,)).fetchone()
            if row is None:
                raise MemoryError_(f"No memory item {item_id}")
            db.execute("UPDATE memory_items SET status=?, archived_at=?, change_reason=?, updated_at=? "
                       "WHERE id=?",
                       (MemoryStatus.ARCHIVED.value, to_iso(self.clock()), bounded(reason, 200),
                        to_iso(self.clock()), item_id))
            self.store.events.append("memory.archived", actor="jarvis", target=f"memory:{item_id}",
                                     memory_id=item_id, payload={"reason": bounded(reason, 120)}, conn=db)
        return self.inspect(item_id)

    def forget(self, item_id: int, *, reason: str, whole_chain: bool = True) -> dict[str, Any]:
        report = self.memory.forget(item_id, whole_chain=whole_chain)
        try:
            with self.store.write() as db:
                db.execute("DELETE FROM memory_embeddings WHERE item_id=?", (item_id,))
                self.store.events.append("memory.erased", actor="jarvis", target=f"memory:{item_id}",
                                         memory_id=None,
                                         payload={"reason": bounded(reason, 200),
                                                  "forgotten_ids": report.get("forgotten_ids", [])},
                                         conn=db)
        except Exception:  # noqa: BLE001 - erasure already happened; the note is best effort
            pass
        return report

    def expire(self, *, episode_max_age_days: int = 120) -> dict[str, Any]:
        purged = self.memory.purge_expired()
        cutoff = self.clock().timestamp() - episode_max_age_days * 86400
        archived = 0
        with self.store.read() as db:
            rows = db.execute("SELECT id, updated_at FROM memory_items WHERE status='active' "
                              "AND kind=? AND category='episodes'", (MemoryKind.EPISODIC.value,)).fetchall()
        for row in rows:
            try:
                stamp = parse_iso(row["updated_at"]).timestamp()
            except Exception:  # noqa: BLE001 - an unparseable timestamp is not expired
                continue
            if stamp < cutoff:
                self.archive(int(row["id"]), reason="episode retention")
                archived += 1
        return {"purged": purged, "archived_episodes": archived, "cutoff_days": episode_max_age_days}

    # =================================================================== entities
    def entities(self, text: str) -> list[str]:
        """Salient entity candidates: capitalised tokens and distinctive words."""
        found: list[str] = []
        for match in _CAPITALISED.findall(text or ""):
            if match.lower() in _STOP:
                continue
            found.append(match.lower())
        for token in _tokens(text):
            if len(token) >= 6 and token not in found:
                found.append(token)
        seen: list[str] = []
        for entity in found:
            if entity not in seen:
                seen.append(entity)
        return seen[:12]

    def _index_entities(self, item_id: int, text: str) -> list[str]:
        entities = self.entities(text)
        if not entities:
            return []
        try:
            with self.store.write() as db:
                for entity in entities:
                    db.execute("INSERT OR IGNORE INTO memory_entities(item_id, entity, kind, created_at) "
                               "VALUES (?,?,?,?)",
                               (item_id, entity, "term", to_iso(self.clock())))
        except Exception:  # noqa: BLE001
            return []
        return entities

    # ================================================================ embeddings
    def _maybe_embed(self, item_id: int, text: str) -> None:
        if not self.embed_by_default or self.embeddings is None:
            return
        try:
            vector = self.embeddings.embed([text])[0]
        except MemoryError_ as exc:
            self.last_embedding_error = str(exc)
            return
        try:
            with self.store.write() as db:
                db.execute("INSERT OR REPLACE INTO memory_embeddings(item_id, model, dim, vector, created_at) "
                           "VALUES (?,?,?,?,?)",
                           (item_id, self.embeddings.name, len(vector), _pack(vector),
                            to_iso(self.clock())))
        except Exception:  # noqa: BLE001
            return

    def _vectors(self, item_ids: Sequence[int]) -> dict[int, list[float]]:
        if not item_ids:
            return {}
        marks = ",".join("?" * len(item_ids))
        with self.store.read() as db:
            rows = db.execute(f"SELECT item_id, vector FROM memory_embeddings WHERE item_id IN ({marks})",
                              list(item_ids)).fetchall()
        return {int(r["item_id"]): _unpack(r["vector"]) for r in rows}

    def _query_vector(self, text: str) -> list[float] | None:
        if self.embeddings is None or not text.strip():
            return None
        try:
            return self.embeddings.embed([text])[0]
        except MemoryError_ as exc:
            self.last_embedding_error = str(exc)
            return None

    # ================================================================= retrieval
    def retrieve(self, query: RetrievalQuery) -> RetrievalResult:
        started = time.monotonic()
        notes: list[str] = []
        items: dict[int, dict[str, Any]] = {}
        lexical: dict[int, float] = {}
        matched: dict[int, set[str]] = {}

        if query.strategy in {"hybrid", "lexical"} and query.text.strip():
            hits = self.memory.search(
                MemoryQuery(query.text, limit=max(query.limit * 4, 12), project_id=query.project_id,
                            category=query.category, kinds=query.kinds,
                            max_sensitivity=Sensitivity(query.max_sensitivity),
                            include_inactive=query.include_inactive))
            best = max((h.score for h in hits), default=0.0) or 1.0
            for hit in hits:
                row = self._row(hit.id)
                if row is None:
                    continue
                items[hit.id] = row
                lexical[hit.id] = max(0.0, hit.score / best)
                matched.setdefault(hit.id, set()).add("lexical")

        if query.strategy in {"hybrid", "recent"}:
            for row in self._recent_rows(query, limit=query.limit * 3):
                items.setdefault(row["id"], row)
                matched.setdefault(row["id"], set()).add("recent")

        if query.strategy in {"hybrid", "important"}:
            for row in self._important_rows(query, limit=query.limit * 3):
                items.setdefault(row["id"], row)
                matched.setdefault(row["id"], set()).add("important")

        if query.strategy in {"hybrid", "entity"}:
            entity_rows = self._entity_rows(query)
            for row in entity_rows:
                items.setdefault(row["id"], row)
                matched.setdefault(row["id"], set()).add("entity")
            if entity_rows:
                notes.append(f"{len(entity_rows)} item(s) matched by entity index")

        if not items:
            return RetrievalResult([], query.strategy, 0,
                                   (time.monotonic() - started) * 1000, self._embedding_name(), notes)

        if query.project_id is not None:
            # Cross-project isolation: memories filed under another project are not
            # candidates at all (project-less memories remain shared context).
            items = {i: row for i, row in items.items()
                     if row.get("project_id") in (None, query.project_id)}
        query_vector = self._query_vector(query.text) if query.strategy == "hybrid" else None
        if query_vector is not None and self.embed_by_default:
            missing = [i for i in items if i not in self._vectors(list(items))]
            for item_id in missing[:24]:        # bounded lazy indexing
                self._maybe_embed(item_id, f"{items[item_id].get('key') or ''} {items[item_id]['value']}")
        vectors = self._vectors(list(items)) if query_vector is not None else {}
        if query_vector is not None and not vectors:
            notes.append("query embedded but no item vectors are available; lexical ranking used")
        now = self.clock()
        max_sensitivity = SENSITIVITY_ORDER[Sensitivity(query.max_sensitivity).value]
        scored: list[RetrievalHit] = []
        for item_id, item in items.items():
            if SENSITIVITY_ORDER.get(item.get("sensitivity"), 2) > max_sensitivity:
                continue
            components: dict[str, float] = {"lexical": lexical.get(item_id, 0.0)}
            age_days = _age_days(item.get("updated_at"), now)
            components["recency"] = 0.5 ** (age_days / 30.0)
            components["importance"] = float(item.get("importance") or 0.5)
            components["entity"] = 1.0 if "entity" in matched.get(item_id, set()) else 0.0
            components["project"] = 1.0 if query.project_id and item.get("project_id") == query.project_id else 0.0
            cosine_score = 0.0
            if query_vector is not None and item_id in vectors:
                cosine_score = max(0.0, cosine(query_vector, vectors[item_id]))
            components["embedding"] = cosine_score
            if query.strategy == "lexical":
                score = components["lexical"]
            elif query.strategy == "recent":
                score = components["recency"]
            elif query.strategy == "important":
                score = components["importance"]
            elif query.strategy == "entity":
                score = 0.7 * components["entity"] + 0.3 * components["importance"]
            else:
                score = (0.45 * components["lexical"] + 0.18 * components["recency"]
                         + 0.12 * components["importance"] + 0.12 * components["entity"]
                         + 0.08 * components["project"] + 0.15 * cosine_score)
            if query.recency_days is not None and age_days > query.recency_days:
                continue
            if float(item.get("importance") or 0.5) < query.min_importance:
                continue
            scored.append(RetrievalHit(item, round(score, 5), components,
                                       tuple(sorted(matched.get(item_id, set())))))
        scored.sort(key=lambda h: (-h.score, h.id))
        return RetrievalResult(scored[:query.limit], query.strategy, len(items),
                              (time.monotonic() - started) * 1000, self._embedding_name(), notes)

    def _embedding_name(self) -> str | None:
        return self.embeddings.name if self.embeddings is not None else None

    def _row(self, item_id: int) -> dict[str, Any] | None:
        with self.store.read() as db:
            row = db.execute("SELECT * FROM memory_items WHERE id=?", (item_id,)).fetchone()
        return dict(row) if row else None

    def _recent_rows(self, query: RetrievalQuery, *, limit: int) -> list[dict[str, Any]]:
        sql = "SELECT * FROM memory_items WHERE 1=1"
        args: list[Any] = []
        if not query.include_inactive:
            sql += " AND status='active'"
        if query.kinds:
            sql += f" AND kind IN ({','.join('?' * len(query.kinds))})"
            args += list(query.kinds)
        if query.category:
            sql += " AND category=? COLLATE NOCASE"
            args.append(query.category)
        if query.project_id:
            sql += " AND (project_id=? OR project_id IS NULL)"
            args.append(query.project_id)
        sql += " ORDER BY updated_at DESC LIMIT ?"
        args.append(max(1, limit))
        with self.store.read() as db:
            return [dict(r) for r in db.execute(sql, args).fetchall()]

    def _important_rows(self, query: RetrievalQuery, *, limit: int) -> list[dict[str, Any]]:
        sql = "SELECT * FROM memory_items WHERE status='active'"
        args: list[Any] = []
        if query.kinds:
            sql += f" AND kind IN ({','.join('?' * len(query.kinds))})"
            args += list(query.kinds)
        if query.category:
            sql += " AND category=? COLLATE NOCASE"
            args.append(query.category)
        if query.project_id:
            sql += " AND (project_id=? OR project_id IS NULL)"
            args.append(query.project_id)
        sql += " ORDER BY importance DESC, updated_at DESC LIMIT ?"
        args.append(max(1, limit))
        with self.store.read() as db:
            return [dict(r) for r in db.execute(sql, args).fetchall()]

    def _entity_rows(self, query: RetrievalQuery) -> list[dict[str, Any]]:
        entities = [e.lower() for e in query.entities] if query.entities else self.entities(query.text)
        if not entities:
            return []
        marks = ",".join("?" * len(entities))
        with self.store.read() as db:
            return [dict(r) for r in db.execute(
                f"SELECT DISTINCT m.* FROM memory_items m JOIN memory_entities e ON e.item_id = m.id "
                f"WHERE e.entity IN ({marks}) AND m.status='active' ORDER BY m.importance DESC LIMIT 40",
                entities).fetchall()]

    # ===================================================================== links
    def link(self, from_id: int, to_id: int, relation: str = "related", *,
             confidence: float = 0.5) -> dict[str, Any]:
        if from_id == to_id:
            raise MemoryError_("A memory cannot link to itself")
        relation = (relation or "related").strip()[:40]
        with self.store.write() as db:
            db.execute("INSERT OR IGNORE INTO memory_links(from_id, to_id, relation, confidence, created_at) "
                       "VALUES (?,?,?,?,?)",
                       (from_id, to_id, relation, float(confidence), to_iso(self.clock())))
            self.store.events.append("memory.linked", actor="jarvis", target=f"memory:{from_id}",
                                     memory_id=from_id,
                                     payload={"to": to_id, "relation": relation}, conn=db)
        return {"from": from_id, "to": to_id, "relation": relation, "confidence": confidence}

    def related(self, item_id: int, *, relation: str | None = None) -> list[dict[str, Any]]:
        sql = ("SELECT l.relation, l.confidence, m.id, m.kind, m.category, m.key, m.value, m.epistemic "
               "FROM memory_links l JOIN memory_items m ON m.id = l.to_id WHERE l.from_id=?")
        args: list[Any] = [item_id]
        if relation:
            sql += " AND l.relation=?"
            args.append(relation)
        sql += " ORDER BY l.confidence DESC, m.id LIMIT 40"
        with self.store.read() as db:
            outgoing = [dict(r) for r in db.execute(sql, args).fetchall()]
            incoming = [dict(r) for r in db.execute(
                "SELECT l.relation, l.confidence, m.id, m.kind, m.category, m.key, m.value, m.epistemic "
                "FROM memory_links l JOIN memory_items m ON m.id = l.from_id WHERE l.to_id=? "
                "ORDER BY l.confidence DESC LIMIT 40", (item_id,)).fetchall()]
        for row in outgoing:
            row["direction"] = "out"
            row["value"] = bounded(row["value"], 200)
        for row in incoming:
            row["direction"] = "in"
            row["value"] = bounded(row["value"], 200)
        return outgoing + incoming

    # ============================================================ consolidation
    def consolidate(self, *, project_id: int | None = None, cosine_threshold: float = 0.97,
                    dry_run: bool = False) -> dict[str, Any]:
        """Archive exact duplicates and link near-duplicates. History is never destroyed."""
        sql = "SELECT * FROM memory_items WHERE status='active'"
        args: list[Any] = []
        if project_id is not None:
            sql += " AND (project_id=? OR project_id IS NULL)"
            args.append(project_id)
        sql += " ORDER BY id"
        with self.store.read() as db:
            rows = [dict(r) for r in db.execute(sql, args).fetchall()]
        by_value: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        for row in rows:
            key = (row["kind"], row["category"].lower(), _normalise(row["value"]))
            by_value.setdefault(key, []).append(row)
        archived: list[dict[str, Any]] = []
        linked: list[dict[str, Any]] = []
        for key, group in by_value.items():
            if len(group) < 2:
                continue
            keeper = max(group, key=lambda r: (float(r.get("importance") or 0.5), r["id"]))
            for other in group:
                if other["id"] == keeper["id"]:
                    continue
                if not dry_run:
                    self.archive(int(other["id"]), reason=f"duplicate of memory:{keeper['id']}")
                    with self.store.write() as db:
                        db.execute("INSERT INTO memory_consolidations(strategy, target_id, source_ids_json, "
                                   "detail_json, created_at) VALUES (?,?,?,?,?)",
                                   ("exact-duplicate", keeper["id"], json.dumps([other["id"]]),
                                    json.dumps({"reason": "identical kind/category/value"}),
                                    to_iso(self.clock())))
                        self.store.events.append("memory.consolidated", actor="jarvis",
                                                 target=f"memory:{keeper['id']}", memory_id=keeper["id"],
                                                 payload={"archived": other["id"], "strategy": "exact-duplicate"},
                                                 conn=db)
                archived.append({"kept": keeper["id"], "archived": other["id"]})
        if self.embeddings is not None and not dry_run:
            linked = self._link_near_duplicates(rows, cosine_threshold)
        return {"items": len(rows), "groups": len(by_value),
                "archived": archived, "linked": linked, "dry_run": dry_run}

    def _link_near_duplicates(self, rows: Sequence[dict[str, Any]],
                              threshold: float) -> list[dict[str, Any]]:
        linked: list[dict[str, Any]] = []
        if not rows:
            return linked
        try:
            vectors = self.embeddings.embed([r["value"] for r in rows])  # type: ignore[union-attr]
        except MemoryError_ as exc:
            self.last_embedding_error = str(exc)
            return linked
        for i in range(len(rows)):
            for j in range(i + 1, len(rows)):
                if rows[i]["id"] == rows[j]["id"]:
                    continue
                if cosine(vectors[i], vectors[j]) >= threshold:
                    try:
                        self.link(int(rows[i]["id"]), int(rows[j]["id"]), "near-duplicate", confidence=0.9)
                        linked.append({"a": rows[i]["id"], "b": rows[j]["id"]})
                    except MemoryError_:
                        continue
        return linked

    # ================================================================ continuity
    def brief(self, *, project_id: int | None = None, session_id: str | None = None,
              limit: int = 5) -> dict[str, Any]:
        """What the owner and planner need to continue work, assembled from memory."""
        project_items = self.retrieve(RetrievalQuery(
            text="project status next steps", kinds=(MemoryKind.PROJECT.value,),
            project_id=project_id, limit=limit, strategy="recent" if not project_id else "hybrid"))
        decisions = self.retrieve(RetrievalQuery(
            text="decision", kinds=(MemoryKind.DECISION.value,), project_id=project_id,
            limit=limit, strategy="recent"))
        episodes = self.retrieve(RetrievalQuery(text="", limit=limit, project_id=project_id,
                                                strategy="recent"))
        preferences = self.retrieve(RetrievalQuery(
            text="preference", kinds=(MemoryKind.PREFERENCE.value,), limit=limit,
            strategy="recent"))
        procedures = self.retrieve(RetrievalQuery(
            text="", kinds=(MemoryKind.PROCEDURE.value,), limit=limit, strategy="important"))
        unfinished = []
        try:
            objectives = getattr(self.store, "objectives", None)
            if objectives is not None:
                for row in objectives.list(limit=20):
                    obj = row if isinstance(row, dict) else row.to_dict()
                    if obj.get("status") not in {"completed", "cancelled", "expired"}:
                        unfinished.append({"id": obj["id"], "objective": bounded(obj.get("objective", ""), 160),
                                           "status": obj.get("status")})
        except Exception:  # noqa: BLE001 - briefs degrade, they never crash
            unfinished = []
        conflicts = self.memory.open_conflicts(limit=10)
        sections = {
            "projects": [h.as_dict() for h in project_items.hits],
            "decisions": [h.as_dict() for h in decisions.hits],
            "recent": [h.as_dict() for h in episodes.hits],
            "preferences": [h.as_dict() for h in preferences.hits],
            "procedures": [h.as_dict() for h in procedures.hits],
            "unfinished_objectives": unfinished[:5],
            "open_conflicts": [{"id": c["id"], "a": c["item_a"], "b": c["item_b"]} for c in conflicts],
        }
        lines: list[str] = []
        if sections["projects"]:
            lines.append("Project context: " + sections["projects"][0]["value"])
        if unfinished:
            lines.append("Unfinished objectives: "
                         + "; ".join(f"{o['id']} ({o['status']})" for o in unfinished[:3]))
        if sections["decisions"]:
            lines.append("Recent decisions: " + " | ".join(d["value"] for d in sections["decisions"][:2]))
        if sections["recent"]:
            lines.append("Recently: " + " | ".join(r["value"] for r in sections["recent"][:2]))
        if sections["preferences"]:
            lines.append("Preferences: " + "; ".join(p["value"] for p in sections["preferences"][:3]))
        if conflicts:
            lines.append(f"{len(conflicts)} unresolved memory conflict(s) need the owner's ruling.")
        return {"sections": sections, "text": " ".join(lines) or "No prior context is stored.",
                "project_id": project_id, "session_id": session_id,
                "counts": {name: len(value) for name, value in sections.items()}}

    # ============================================================= transparency
    def inspect(self, item_id: int) -> dict[str, Any]:
        item = self.memory.get(item_id)
        if item is None:
            raise MemoryError_(f"No memory item {item_id}")
        return {"item": item, "history": self.memory.history(item_id),
                "related": self.related(item_id),
                "entities": self.item_entities(item_id),
                "embedding": self.embedding_info(item_id),
                "events": self._item_events(item_id)}

    def item_entities(self, item_id: int) -> list[str]:
        with self.store.read() as db:
            return [r["entity"] for r in db.execute(
                "SELECT entity FROM memory_entities WHERE item_id=? ORDER BY entity", (item_id,)).fetchall()]

    def embedding_info(self, item_id: int) -> dict[str, Any] | None:
        with self.store.read() as db:
            row = db.execute("SELECT model, dim, created_at FROM memory_embeddings WHERE item_id=?",
                             (item_id,)).fetchone()
        return dict(row) if row else None

    def _item_events(self, item_id: int) -> list[dict[str, Any]]:
        with self.store.read() as db:
            rows = db.execute("SELECT id, ts, kind, actor, decision, payload_json FROM events "
                              "WHERE memory_id=? ORDER BY id DESC LIMIT 20", (item_id,)).fetchall()
        return [{"id": r["id"], "ts": r["ts"], "kind": r["kind"], "actor": r["actor"],
                 "decision": r["decision"], "payload": json.loads(r["payload_json"])} for r in rows]

    def stats(self) -> dict[str, Any]:
        with self.store.read() as db:
            by_kind = {r["kind"]: r["n"] for r in db.execute(
                "SELECT kind, COUNT(*) AS n FROM memory_items GROUP BY kind").fetchall()}
            by_status = {r["status"]: r["n"] for r in db.execute(
                "SELECT status, COUNT(*) AS n FROM memory_items GROUP BY status").fetchall()}
            links = db.execute("SELECT COUNT(*) AS n FROM memory_links").fetchone()["n"]
            entities = db.execute("SELECT COUNT(DISTINCT entity) AS n FROM memory_entities").fetchone()["n"]
            embeddings = db.execute("SELECT COUNT(*) AS n FROM memory_embeddings").fetchone()["n"]
            consolidations = db.execute("SELECT COUNT(*) AS n FROM memory_consolidations").fetchone()["n"]
            avg_importance = db.execute(
                "SELECT AVG(importance) AS v FROM memory_items WHERE status='active'").fetchone()["v"]
        return {"by_kind": by_kind, "by_status": by_status, "links": links, "entities": entities,
                "embeddings": embeddings, "consolidations": consolidations,
                "avg_importance": round(float(avg_importance or 0), 3),
                "conflicts_open": len(self.memory.open_conflicts(limit=100)),
                "embedding_backend": self._embedding_backend_info()}

    def _embedding_backend_info(self) -> dict[str, Any] | None:
        if self.embeddings is None:
            return None
        info = {"name": self.embeddings.name, "dim": self.embeddings.dim}
        as_dict = getattr(self.embeddings, "as_dict", None)
        if callable(as_dict):
            info.update(as_dict())
        else:
            info["kind"] = getattr(self.embeddings, "kind", "unknown")
        if self.last_embedding_error:
            info["last_error"] = self.last_embedding_error
        return info


def _age_days(stamp: str | None, now: Any) -> float:
    from .util import parse_iso
    if not stamp:
        return 365.0
    try:
        return max(0.0, (now - parse_iso(stamp)).total_seconds() / 86400.0)
    except Exception:  # noqa: BLE001
        return 365.0


def build_embeddings(settings: Any) -> EmbeddingBackend | None:
    """Choose the configured embedding backend (``JARVIS_EMBEDDINGS``).

    ``""``      -> none: retrieval is purely lexical/recency/importance/entity.
    ``"hash"``  -> the built-in lexical feature hashing backend (no model needed).
    ``"ollama:<model>"`` -> a real local endpoint; reachability is not assumed, and a
                            failure is reported by ``last_embedding_error``.
    """
    choice = str(getattr(settings, "embeddings", "") or "").strip().lower()
    if not choice or choice == "none":
        return None
    if choice == "hash":
        return HashEmbedding()
    if choice.startswith("ollama:"):
        model = choice.split(":", 1)[1].strip()
        if not model:
            return None
        base = str(getattr(settings, "ollama_url", "") or "http://127.0.0.1:11434")
        return OllamaEmbedding(model, base_url=base)
    raise ValueError("JARVIS_EMBEDDINGS must be '', 'hash' or 'ollama:<model>'")
