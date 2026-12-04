"""Reference resolution over real state (Mission 004).

"this", "that", "it", "the other one", "the usual", "continue", "finish it",
"fix this", "do the rest", "make it better", "sort this out", "optimize it" are
not keywords to be pattern-matched into a canned reply. They are *queries against
the system's own state*: the conversation so far, objectives that are still
unfinished, the last thing that failed, files in the workspace, projects that
memory knows about and the owner's preferences.

The resolver returns either one grounded target, a short clarification question
when two candidates are genuinely tied, or an honest "I cannot tell what 'this'
is" -- never a guess dressed up as knowledge.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .contracts import MemoryQuery
from .util import bounded

REFERRING = re.compile(
    r"\b(this|that|it|these|those|the other one|the other|the usual|the same|again|"
    r"continue|resume|finish it|finish that|do the rest|make it better|sort this out|"
    r"sort that out|optimize it|optimise it|fix this|fix that|what about that)\b", re.I)

_STOPWORDS = {
    "the", "a", "an", "this", "that", "it", "these", "those", "and", "or", "but", "to",
    "of", "for", "in", "on", "with", "please", "can", "you", "i", "we", "my", "our",
    "is", "are", "was", "were", "be", "do", "does", "did", "just", "now", "then", "so",
    "other", "one", "usual", "same", "again", "continue", "resume", "finish", "rest",
    "make", "better", "sort", "out", "optimize", "optimise", "fix", "what", "about",
    "should", "would", "could", "me", "have", "has", "had", "get", "got", "there",
}

_FINISH_WORDS = re.compile(r"\b(continue|resume|finish|rest|carry on|pick up)\b", re.I)
_REPAIR_WORDS = re.compile(r"\b(fix|broken|broke|failed|failing|error|wrong|stuck|sort this out)\b", re.I)
_IMPROVE_WORDS = re.compile(r"\b(better|improve|optimize|optimise|clean up|tidy|polish)\b", re.I)
_USUAL_WORDS = re.compile(r"\b(the usual|as usual|same as before|like last time)\b", re.I)
_ORDINAL_OTHER = re.compile(r"\b(the other|the other one|the second)\b", re.I)


def content_words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9][a-z0-9_\-]{1,}", (text or "").lower())
            if w not in _STOPWORDS and len(w) > 2]


def has_reference(text: str) -> bool:
    return bool(REFERRING.search(text or ""))


@dataclass(frozen=True)
class Candidate:
    kind: str                    # objective | operation | file | preference | memory | project
    id: str
    label: str
    detail: str = ""
    score: float = 0.0
    reasons: tuple[str, ...] = ()
    trust: str = "trusted"

    def as_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "id": self.id, "label": self.label,
                "detail": bounded(self.detail, 200), "score": round(self.score, 3),
                "reasons": list(self.reasons), "trust": self.trust}


@dataclass
class Resolution:
    text: str
    kind: str                    # none | resolved | ambiguous | unresolved
    target: Candidate | None = None
    candidates: list[Candidate] = field(default_factory=list)
    question: str | None = None
    reasons: list[str] = field(default_factory=list)

    @property
    def is_reference(self) -> bool:
        return self.kind != "none"

    def as_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "text": bounded(self.text, 200),
                "target": self.target.as_dict() if self.target else None,
                "candidates": [c.as_dict() for c in self.candidates],
                "question": self.question, "reasons": self.reasons}


def _overlap(a: list[str], b: list[str]) -> float:
    if not a or not b:
        return 0.0
    shared = len(set(a) & set(b))
    return shared / max(len(set(a)), 1)


class ReferenceResolver:
    """Grounds a referring expression in current state."""

    def __init__(self, store: Any, *, objectives: Any = None, memory: Any = None,
                 workspace: Any = None, recall: Any = None):
        self.store = store
        self.recall = recall
        self.objectives = objectives if objectives is not None else getattr(store, "objectives", None)
        self.memory = memory if memory is not None else store.memory
        self.workspace = workspace

    # ------------------------------------------------------------------ state
    def _last_focus(self, session_id: str | None) -> str | None:
        if session_id:
            with self.store.read() as db:
                row = db.execute(
                    "SELECT objective_id FROM pipeline_runs WHERE session_id=? AND objective_id IS NOT NULL "
                    "ORDER BY started_at DESC LIMIT 1", (session_id,)).fetchone()
                if row and row["objective_id"]:
                    return str(row["objective_id"])
                row = db.execute(
                    "SELECT payload_json FROM events WHERE session_id=? AND payload_json LIKE '%objective_id%' "
                    "ORDER BY id DESC LIMIT 1", (session_id,)).fetchone()
                if row:
                    import json
                    try:
                        payload = json.loads(row["payload_json"])
                    except ValueError:
                        payload = {}
                    if isinstance(payload.get("objective_id"), str):
                        return payload["objective_id"]
        return None

    def _unfinished_objectives(self, limit: int = 8) -> list[dict[str, Any]]:
        if self.objectives is None:
            return []
        try:
            rows = self.objectives.list(limit=40)
        except Exception:  # noqa: BLE001 - resolution degrades, never crashes
            return []
        unfinished = []
        for row in rows:
            obj = row if isinstance(row, dict) else row.to_dict()
            if obj.get("status") in {"completed", "cancelled", "expired"}:
                continue
            unfinished.append(obj)
        unfinished.sort(key=lambda o: str(o.get("updated_at") or ""), reverse=True)
        return unfinished[:limit]

    def _recent_failures(self, session_id: str | None, limit: int = 4) -> list[dict[str, Any]]:
        sql = ("SELECT id, capability, status, error_type, requested_at FROM operations "
               "WHERE status IN ('failed','interrupted') ")
        args: list[Any] = []
        if session_id:
            sql += "AND session_id=? "
            args.append(session_id)
        sql += "ORDER BY id DESC LIMIT ?"
        args.append(limit)
        try:
            with self.store.read() as db:
                return [dict(r) for r in db.execute(sql, args).fetchall()]
        except Exception:  # noqa: BLE001
            return []

    # -------------------------------------------------------------- candidates
    def candidates(self, text: str, *, session_id: str | None = None) -> list[Candidate]:
        words = content_words(text)
        focus = self._last_focus(session_id)
        out: list[Candidate] = []
        unfinished = self._unfinished_objectives()
        stamps = sorted({str(o.get("updated_at") or "") for o in unfinished}, reverse=True)
        for index, obj in enumerate(unfinished):
            objective_text = f"{obj.get('objective','')} {obj.get('request','')}"
            overlap = _overlap(words, content_words(objective_text))
            # Recency is real evidence: when the owner says "that", the work they were just
            # looking at is the most likely referent. Objectives updated in the same instant
            # are genuinely tied and receive the same bonus, so the tie is not broken by
            # iteration order.
            stamp = str(obj.get("updated_at") or "")
            recency = 0.2 if stamp == stamps[0] else (0.1 if len(stamps) > 1 and stamp == stamps[1] else 0.0)
            score = 0.3 + recency + 0.5 * overlap
            reasons = [f"overlap:{overlap:.2f}"] if overlap else []
            if stamp == stamps[0]:
                reasons.append("most_recent_unfinished")
            if focus and obj.get("id") == focus:
                score += 0.35
                reasons.append("conversation_focus")
            if _FINISH_WORDS.search(text):
                score += 0.3
                reasons.append("unfinished_objective")
            if _IMPROVE_WORDS.search(text):
                score += 0.1
                reasons.append("improvement_target")
            out.append(Candidate("objective", str(obj.get("id")), bounded(obj.get("objective", ""), 120),
                                 detail=str(obj.get("status")), score=min(score, 1.5),
                                 reasons=tuple(reasons)))
        for op in self._recent_failures(session_id):
            score = 0.2
            reasons = ["recent_failure"]
            if _REPAIR_WORDS.search(text):
                score += 0.6
                reasons.append("repair_request")
            if focus and str(op.get("id")) in (focus or ""):
                score += 0.2
            out.append(Candidate("operation", f"op:{op['id']}",
                                 f"{op.get('capability')} ({op.get('status')})",
                                 detail=str(op.get("error_type") or ""), score=min(score, 1.5),
                                 reasons=tuple(reasons), trust="trusted"))
        if self.workspace is not None and words:
            # Search on content words, not the raw sentence: the workspace search counts every
            # term, so "what time is it" matched any file containing "is"/"it" and turned a
            # self-contained question into "which file do you mean?" (Mission 014).
            paths: list[str] = []
            try:
                found = self.workspace.search(" ".join(words), limit=4)
                paths += [m.get("path") for m in (found.get("matches") or []) if isinstance(m, dict)]
                paths += list(found.get("paths") or [])
            except Exception:  # noqa: BLE001 - content search is one source, not the only one
                pass
            # Filename discovery: "that release notes file" must be groundable by name even
            # when the file's *content* does not mention the request words.
            for word in sorted(set(words), key=len, reverse=True)[:3]:
                if len(word) < 4:
                    continue
                try:
                    hit = self.workspace.find(f"*{word}*", limit=2)
                    paths += [m.get("path") for m in (hit.get("matches") or []) if isinstance(m, dict)]
                except Exception:  # noqa: BLE001
                    continue
            seen: set[str] = set()
            for path in paths:
                if not path or path in seen:
                    continue
                seen.add(path)
                path_words = content_words(re.sub(r"[^a-z0-9]+", " ", str(path).lower()))
                overlap = _overlap(words, path_words)
                out.append(Candidate("file", str(path), str(path), detail="workspace match",
                                     score=0.35 + 0.6 * overlap,
                                     reasons=(f"path_overlap:{overlap:.2f}",)))
        if _USUAL_WORDS.search(text):
            try:
                prefs = self.memory.preferences()
            except Exception:  # noqa: BLE001
                prefs = {}
            for key, value in list(prefs.items())[:3]:
                out.append(Candidate("preference", f"pref:{key}", f"{key}={bounded(value, 80)}",
                                     detail="owner preference", score=0.85,
                                     reasons=("the_usual",)))
        if self.recall is not None and words:
            from .recall import RetrievalQuery
            try:
                recalled = self.recall.retrieve(RetrievalQuery(text=text, limit=6))
            except Exception:  # noqa: BLE001
                recalled = None
            for hit in (recalled.hits if recalled else []):
                item = hit.item
                overlap = _overlap(words, content_words(f"{item.get('key') or ''} {item['value']}"))
                if overlap <= 0:
                    continue
                kind = "project" if item["kind"] in {"project", "semantic"} else "memory"
                out.append(Candidate(kind, f"mem:{hit.id}", bounded(str(item["value"]), 120),
                                     detail=f"{item['category']}/{item.get('key') or '-'}",
                                     score=0.15 + 0.45 * overlap + 0.1 * hit.components.get("importance", 0),
                                     reasons=(f"memory_overlap:{overlap:.2f}", "recall"),
                                     trust="trusted" if item["epistemic"] in {"stated", "verified"} else "mixed"))
        elif self.memory is not None and words:
            try:
                hits = self.memory.search(MemoryQuery(text, limit=4))
            except Exception:  # noqa: BLE001
                hits = []
            for hit in hits:
                overlap = _overlap(words, content_words(f"{hit.key or ''} {hit.value}"))
                if overlap <= 0:
                    continue
                out.append(Candidate("memory", f"mem:{hit.id}",
                                     bounded(hit.value, 120), detail=f"{hit.category}/{hit.key or '-'}",
                                     score=0.1 + 0.45 * overlap,
                                     reasons=(f"memory_overlap:{overlap:.2f}",),
                                     trust="trusted" if hit.epistemic in {"stated", "verified"} else "mixed"))
        out.sort(key=lambda c: (-c.score, c.kind, c.id))
        return out

    # --------------------------------------------------------------- resolving
    def resolve(self, text: str, *, session_id: str | None = None,
                allow_question: bool = True) -> Resolution:
        text = text or ""
        if not has_reference(text):
            return Resolution(text=text, kind="none", reasons=["no_referring_expression"])
        found = self.candidates(text, session_id=session_id)
        if _ORDINAL_OTHER.search(text) and len(found) >= 2:
            # "the other one" means the best candidate that is *not* the focus.
            focus = self._last_focus(session_id)
            rest = [c for c in found if not (c.kind == "objective" and c.id == focus)]
            if rest:
                found = rest
                best = rest[0]
                clear = len(rest) == 1 or best.score - rest[1].score > 0.05
                if best.score >= 0.3 and clear:
                    return Resolution(text=text, kind="resolved", target=best,
                                      candidates=rest[:3],
                                      reasons=[f"ordinal_selection={best.kind}:{best.id}", *best.reasons])
        strong = [c for c in found if c.score >= 0.45]
        if not strong:
            question = ("I cannot tell what that refers to yet. Which objective, file or earlier "
                        "request do you mean?")
            return Resolution(text=text, kind="unresolved", candidates=found[:5],
                              question=question if allow_question else None,
                              reasons=["no_grounded_candidate"])
        top = strong[0]
        reasons = [f"top={top.kind}:{top.id}", *top.reasons]
        if len(strong) > 1 and abs(strong[0].score - strong[1].score) < 0.1:
            options = strong[:3]
            labels = "; ".join(f"{c.label} ({c.kind})" for c in options)
            return Resolution(text=text, kind="ambiguous", candidates=options,
                              question=f"Which one do you mean: {labels}?",
                              reasons=reasons + ["near_tie"])
        return Resolution(text=text, kind="resolved", target=top, candidates=strong[:3],
                          reasons=reasons)
