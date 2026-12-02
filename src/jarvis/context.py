"""Context assembly with explicit budgets, priorities and provenance (Mission 004).

The assembler answers one question: *what is the smallest set of true statements
that lets the next step be taken well?* Every section carries its source, its
trust level and a priority; when the budget is exceeded the lowest-priority
sections are dropped (or compressed) and the omissions are recorded, so a reply
built from a truncated context can say so instead of pretending it saw
everything.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from .charter import untrusted_block
from .contracts import MemoryQuery
from .util import bounded

DEFAULT_BUDGET = 6000
SECTION_CAP = 1400
MAX_SECTIONS = 14


@dataclass(frozen=True)
class ContextSection:
    name: str
    text: str
    priority: int              # lower number = more important
    source: str
    trust: str = "trusted"     # "trusted" | "untrusted" | "mixed"
    kind: str = "facts"        # facts | history | state | capability | request | warning

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "priority": self.priority, "source": self.source,
                "trust": self.trust, "kind": self.kind, "chars": len(self.text)}


@dataclass
class AssembledContext:
    sections: list[ContextSection]
    budget: int
    omitted: list[dict[str, Any]] = field(default_factory=list)
    compressed: list[str] = field(default_factory=list)
    digest: str = ""

    @property
    def used(self) -> int:
        return sum(len(s.text) for s in self.sections)

    @property
    def has_untrusted(self) -> bool:
        return any(s.trust != "trusted" for s in self.sections)

    def names(self) -> list[str]:
        return [s.name for s in self.sections]

    def render(self) -> str:
        if not self.sections:
            return ""
        parts = []
        for section in self.sections:
            body = section.text
            if section.trust != "trusted":
                body = untrusted_block(f"context:{section.name}", body, limit=len(body) + 40)
            parts.append(f"## {section.name} ({section.source})\n{body}")
        return "\n\n".join(parts)

    def as_dict(self) -> dict[str, Any]:
        return {"budget": self.budget, "used": self.used, "digest": self.digest,
                "sections": [s.as_dict() for s in self.sections],
                "omitted": self.omitted, "compressed": self.compressed}


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]


def compress_text(text: str, limit: int) -> tuple[str, bool]:
    """Keep the leading sentences that fit ``limit`` characters, marking the cut."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text, False
    kept: list[str] = []
    size = 0
    for sentence in _sentences(text):
        if size + len(sentence) + 1 > max(40, limit - 14):
            break
        kept.append(sentence)
        size += len(sentence) + 1
    if not kept:
        return bounded(text, max(40, limit - 14)).rstrip() + " … [truncated]", True
    return " ".join(kept) + " … [truncated]", True


def _dedupe(lines: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for line in lines:
        key = re.sub(r"\s+", " ", line.strip().lower())
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(line.strip())
    return out


class ContextAssembler:
    """Builds a budgeted, provenance-carrying context for one request."""

    def __init__(self, store: Any, *, objectives: Any = None, memory: Any = None,
                 workspace: Any = None, registry: Any = None, clock: Any = None,
                 recall: Any = None):
        self.store = store
        self.recall = recall
        self.objectives = objectives if objectives is not None else getattr(store, "objectives", None)
        self.memory = memory if memory is not None else store.memory
        self.workspace = workspace
        self.registry = registry
        self.clock = clock or store.now
        self.last: AssembledContext | None = None

    # --------------------------------------------------------------- gathering
    def _recent_episodes(self, session_id: str | None, limit: int = 6) -> list[str]:
        if not session_id:
            return []
        with self.store.read() as db:
            rows = db.execute(
                "SELECT kind, text, ts FROM events WHERE session_id=? AND text IS NOT NULL "
                "AND kind IN ('message.received','response.produced') ORDER BY id DESC LIMIT ?",
                (session_id, limit)).fetchall()
        out = []
        for row in reversed(rows):
            role = "owner" if row["kind"] == "message.received" else "jarvis"
            out.append(f"{role}: {bounded(str(row['text']), 220)}")
        return out

    def _memory_section(self, query_text: str, *, project_id: int | None,
                        limit: int = 6) -> tuple[list[str], list[int]]:
        if self.recall is not None:
            return self._recalled_memory_section(query_text, project_id=project_id, limit=limit)
        try:
            hits = self.memory.search(MemoryQuery(query_text, limit=limit, project_id=project_id))
        except Exception:  # noqa: BLE001 - retrieval failure must not break assembly
            return [], []
        lines: list[str] = []
        for hit in hits:
            label = f"{hit.category}/{hit.key}" if hit.key else hit.category
            caveat = []
            if hit.epistemic not in {"verified", "stated"}:
                caveat.append(f"{hit.epistemic}/{hit.confidence}")
            if hit.stale:
                caveat.append("may be stale")
            if hit.conflicts_with:
                caveat.append(f"conflicts with {len(hit.conflicts_with)}")
            suffix = f" [{' ; '.join(caveat)}]" if caveat else ""
            lines.append(f"- {label}: {bounded(hit.value, 240)} (source: {hit.source}){suffix}")
        return _dedupe(lines), [h.id for h in hits]

    def _recalled_memory_section(self, query_text: str, *, project_id: int | None,
                                 limit: int) -> tuple[list[str], list[int]]:
        from .recall import RetrievalQuery
        try:
            result = self.recall.retrieve(RetrievalQuery(
                text=query_text, limit=limit, project_id=project_id, include_inactive=False))
        except Exception:  # noqa: BLE001
            return [], []
        lines: list[str] = []
        for hit in result.hits:
            item = hit.item
            label = f"{item['category']}/{item['key']}" if item.get("key") else item["category"]
            caveat = []
            if item["epistemic"] not in {"verified", "stated"}:
                caveat.append(f"{item['epistemic']}/{item['confidence']}")
            if item["status"] != "active":
                caveat.append(item["status"])
            if hit.components.get("importance", 0) >= 0.7:
                caveat.append("important")
            suffix = f" [{' ; '.join(caveat)}]" if caveat else ""
            lines.append(f"- {label}: {bounded(str(item['value']), 240)} "
                         f"(source: {item['source']}; relevance {hit.components.get('lexical', 0):.2f}){suffix}")
        return _dedupe(lines), [h.id for h in result.hits]

    def _objective_lines(self) -> list[str]:
        if self.objectives is None:
            return []
        try:
            active = self.objectives.list(limit=8)
        except Exception:  # noqa: BLE001
            return []
        lines = []
        for obj in active:
            if not isinstance(obj, dict):
                obj = obj.to_dict()
            state = obj.get("status")
            if state in {"completed", "cancelled", "expired"}:
                continue  # blocked/awaiting objectives still shape what the owner needs next
            criteria = obj.get("success_criteria") or []
            lines.append(f"- {obj.get('id')} [{state}] {bounded(obj.get('objective', ''), 160)}"
                         + (f" ({len(criteria)} criteria)" if criteria else ""))
        return lines[:6]

    def _workspace_lines(self, query_text: str) -> list[str]:
        if self.workspace is None:
            return []
        try:
            found = self.workspace.search(query_text, limit=5)
        except Exception:  # noqa: BLE001
            return []
        if not isinstance(found, dict):
            return []
        paths = [m.get("path") for m in (found.get("matches") or []) if isinstance(m, dict)]
        paths += list(found.get("paths") or [])
        paths = [p for p in paths if p]
        if not paths:
            return []
        return [f"- {bounded(str(p), 180)}" for p in paths[:5]]

    def _capability_lines(self) -> list[str]:
        if self.registry is None:
            return []
        try:
            tools = self.registry.tools()
        except Exception:  # noqa: BLE001
            return []
        names = sorted(t.name for t in tools if getattr(t, "risk", "read") == "read")
        return ["read-only: " + ", ".join(names[:24])] if names else []

    def _preference_lines(self) -> list[str]:
        try:
            prefs = self.memory.preferences()
        except Exception:  # noqa: BLE001
            return []
        return [f"- {k}: {bounded(v, 120)}" for k, v in list(prefs.items())[:8]]

    # --------------------------------------------------------------- assembling
    def assemble(self, request_text: str, *, session_id: str | None = None,
                 project_id: int | None = None, purpose: str = "respond",
                 objective_id: str | None = None, extra: Iterable[ContextSection] = (),
                 budget: int = DEFAULT_BUDGET, persist: bool = True) -> AssembledContext:
        budget = max(400, int(budget))
        sections: list[ContextSection] = [
            ContextSection("request", bounded(request_text, 800), 0, "owner", "trusted",
                           "request"),
        ]
        memory_lines, memory_ids = self._memory_section(request_text, project_id=project_id)
        if memory_lines:
            sections.append(ContextSection("memory", "\n".join(memory_lines), 2, "memory_store",
                                           "trusted", "facts"))
        prefs = self._preference_lines()
        if prefs:
            sections.append(ContextSection("preferences", "\n".join(prefs), 3,
                                           "memory_store", "trusted", "facts"))
        episodes = self._recent_episodes(session_id)
        if episodes:
            sections.append(ContextSection("conversation", "\n".join(episodes), 4,
                                           f"session:{session_id}", "trusted", "history"))
        objectives = self._objective_lines()
        if objectives:
            sections.append(ContextSection("active_objectives", "\n".join(objectives), 2,
                                           "objective_store", "trusted", "state"))
        files = self._workspace_lines(request_text)
        if files:
            sections.append(ContextSection("workspace_matches", "\n".join(files), 6,
                                           "workspace", "trusted", "state"))
        caps = self._capability_lines()
        if caps:
            sections.append(ContextSection("capabilities", "\n".join(caps), 8, "registry",
                                           "trusted", "capability"))
        sections.extend(extra)
        sections = self._fit(sections, budget)
        digest = hashlib.sha256(
            "\n".join(f"{s.name}:{s.text}" for s in sections).encode("utf-8")).hexdigest()[:16]
        assembled = AssembledContext(sections=sections, budget=budget, digest=digest)
        assembled.omitted = getattr(self, "_omitted", [])
        assembled.compressed = getattr(self, "_compressed", [])
        self.last = assembled
        if persist and memory_ids:
            self._mark_used(memory_ids)
        if persist:
            self._snapshot(assembled, session_id=session_id, objective_id=objective_id,
                           purpose=purpose)
        return assembled

    def _fit(self, sections: list[ContextSection], budget: int) -> list[ContextSection]:
        ordered = sorted(sections, key=lambda s: (s.priority, s.name))
        used = 0
        kept: list[ContextSection] = []
        omitted: list[dict[str, Any]] = []
        compressed: list[str] = []
        for section in ordered:
            if len(kept) >= MAX_SECTIONS:
                omitted.append({"name": section.name, "reason": "section_limit"})
                continue
            remaining = budget - used
            if remaining <= 80:
                omitted.append({"name": section.name, "reason": "budget_exhausted"})
                continue
            cap = min(SECTION_CAP, remaining)
            text = section.text
            if len(text) > cap:
                text, cut = compress_text(text, cap)
                if cut:
                    compressed.append(section.name)
            if not text.strip():
                omitted.append({"name": section.name, "reason": "empty_after_compression"})
                continue
            kept.append(ContextSection(section.name, text, section.priority, section.source,
                                       section.trust, section.kind))
            used += len(text)
        self._omitted = omitted
        self._compressed = compressed
        return kept

    def _mark_used(self, memory_ids: list[int]) -> None:
        try:
            self.memory.touch(memory_ids)
        except Exception:  # noqa: BLE001
            pass

    def _snapshot(self, assembled: AssembledContext, *, session_id: str | None,
                  objective_id: str | None, purpose: str) -> None:
        try:
            with self.store.write() as db:
                db.execute(
                    "INSERT INTO context_snapshots(created_at, session_id, objective_id, purpose, "
                    "budget_chars, used_chars, digest, sections_json, omitted_json) "
                    "VALUES (?,?,?,?,?,?,?,?,?)",
                    (self.clock().isoformat(), session_id, objective_id, purpose,
                     assembled.budget, assembled.used, assembled.digest,
                     json.dumps([s.as_dict() for s in assembled.sections]),
                     json.dumps(assembled.omitted)))
        except Exception:  # noqa: BLE001 - recording context is diagnostic, not essential
            pass

    # ------------------------------------------------------------- diagnostics
    def recent(self, limit: int = 10) -> list[dict[str, Any]]:
        with self.store.read() as db:
            rows = db.execute(
                "SELECT * FROM context_snapshots ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [{"id": r["id"], "created_at": r["created_at"], "purpose": r["purpose"],
                 "session_id": r["session_id"], "budget": r["budget_chars"],
                 "used": r["used_chars"], "digest": r["digest"],
                 "sections": json.loads(r["sections_json"]),
                 "omitted": json.loads(r["omitted_json"])} for r in rows]
