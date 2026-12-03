"""Intent understanding grounded in state (Mission 004).

The rule interpreter (:mod:`jarvis.interpret`) recognises the handful of
commands with an unambiguous grammar ("remember x is y", "time"). This module
sits above it and answers the wider question: *what is the owner trying to
bring about, given everything the system already knows?*

Signals are collected from real sources -- the conversation, unfinished
objectives, recent failed actions, the workspace, memory, the capability
registry and the owner's preferences -- and each one appears in the result so a
decision can be audited. A model may be consulted only when the deterministic
signals are genuinely inconclusive, and only for a small, schema-checked
classification (never for free-form reasoning).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .contracts import Intent, to_dict
from .gateway import TaskProfile
from .interpret import interpret
from .references import ReferenceResolver, Resolution, has_reference
from .util import bounded

KINDS = ("question", "task", "objective", "control", "approval", "chit_chat", "reference_action")
ROUTES = ("deterministic", "objective", "model")

_ACTION_VERBS = re.compile(
    r"\b(fix|build|write|create|add|update|refactor|research|find|search|compare|summari[sz]e|"
    r"organi[sz]e|sort|clean|delete|remove|move|rename|migrate|implement|test|verify|review|"
    r"check|design|plan|analyse|analyze|generate|produce|collect|gather|read|open|run)\b", re.I)
_QUESTION_START = re.compile(r"^(what|who|when|where|why|how|which|do|does|did|can|could|would|"
                             r"should|is|are|was|were|will)\b", re.I)
_POLITE_TASK = re.compile(r"\b(can you|could you|please|i need you to|i want you to|go ahead and)\b", re.I)
_MULTI_STEP = re.compile(r"\b(then|after that|and then|first|next|finally|followed by)\b", re.I)

RISK_VERBS: dict[str, tuple[str, str]] = {
    # verb -> (risk, reversibility)
    "delete": ("dangerous", "irreversible"),
    "remove": ("dangerous", "irreversible"),
    "wipe": ("dangerous", "irreversible"),
    "drop": ("dangerous", "irreversible"),
    "shutdown": ("dangerous", "irreversible"),
    "kill": ("dangerous", "irreversible"),
    "send": ("write", "external"),
    "post": ("write", "external"),
    "email": ("write", "external"),
    "pay": ("dangerous", "irreversible"),
    "transfer": ("dangerous", "irreversible"),
    "install": ("dangerous", "reversible"),
    "write": ("write", "reversible"),
    "create": ("write", "reversible"),
    "save": ("write", "reversible"),
    "edit": ("write", "reversible"),
    "update": ("write", "reversible"),
    "move": ("write", "reversible"),
    "rename": ("write", "reversible"),
    "remember": ("write", "reversible"),
    "schedule": ("write", "reversible"),
    "download": ("network", "reversible"),
    "browse": ("network", "reversible"),
    "fetch": ("network", "reversible"),
    "search": ("network", "reversible"),
}

#: Capabilities a request can ask for *by name* even before a tool is registered.
#: When the registry grows (research, computer control, perception) these resolve to
#: real tools; until then the request is reported as needing something unavailable
#: instead of being silently ignored or faked.
REQUESTED_CAPABILITIES: tuple[tuple[str, "re.Pattern[str]"], ...] = (
    ("web.search", re.compile(r"\b(search the web|web search|google (it|this)|look (it )?up online|"
                              r"browse the web|find sources|research (the )?web)\b", re.I)),
    ("computer.ui", re.compile(r"\b(click|double[- ]click|right[- ]click|type into|press (the )?key|"
                               r"open the (app|application|window)|switch (to|window)|screenshot)\b", re.I)),
    ("perception.ocr", re.compile(r"\b(ocr|read the text (from|in|on) (the |this )?(image|screenshot|"
                                  r"photo|picture)|extract text from (the )?(image|screenshot))\b", re.I)),
    ("perception.analyze", re.compile(r"\b(what('s| is) (in|on) (the|this) (image|screenshot|photo|screen)|"
                                      r"describe (the|this) (image|screenshot|chart|diagram)|"
                                      r"analyse (the|this) (image|chart))\b", re.I)),
    # Financial and communications actions have no generic adapter by design: they are named
    # so the refusal is specific, and they stay absent until a dedicated, approval-gated
    # integration exists (Mission 007 permission categories).
    ("payments.transfer", re.compile(r"\b(transfer|wire)\s+(money|funds|\d+|₹|rs\.?|rupees|\$)|"
                                     r"\bpay\s+(the\s+)?(invoice|rent|bill|landlord|vendor)\b", re.I)),
    ("email.send", re.compile(r"\b(send|forward)\b[^.]{0,60}\b(email|e-mail|mail)\b|"
                              r"\bemail\s+(this|that|them|him|her|it)\b", re.I)),
)

_DETERMINISTIC_INTENTS = {
    Intent.TIME, Intent.CALCULATE, Intent.REMEMBER, Intent.FORGET, Intent.CORRECT,
    Intent.APPROVE, Intent.DENY, Intent.RESUME, Intent.CAPABILITIES, Intent.PREFERENCE,
    Intent.TASK_DONE, Intent.TASK_BLOCK, Intent.TASK_START, Intent.REMIND, Intent.IDEA,
}


@dataclass(frozen=True)
class Signal:
    name: str
    value: Any
    source: str
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "value": self.value, "source": self.source,
                "detail": bounded(self.detail, 160)}


@dataclass
class IntentAnalysis:
    text: str
    kind: str
    goal: str
    confidence: float
    route: str
    signals: list[Signal] = field(default_factory=list)
    resolution: Resolution | None = None
    rule_intent: str | None = None
    slots: dict[str, Any] = field(default_factory=dict)
    risk: str = "read"
    reversibility: str = "reversible"
    requires: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    needs_approval: bool = False
    preferences: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def signal(self, name: str, value: Any, source: str, detail: str = "") -> None:
        self.signals.append(Signal(name, value, source, detail))

    def as_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "goal": bounded(self.goal, 400), "confidence": round(self.confidence, 3),
                "route": self.route, "rule_intent": self.rule_intent, "slots": to_dict(self.slots),
                "signals": [s.as_dict() for s in self.signals],
                "resolution": self.resolution.as_dict() if self.resolution else None,
                "risk": self.risk, "reversibility": self.reversibility,
                "requires": self.requires, "missing": self.missing,
                "needs_approval": self.needs_approval,
                "preferences": dict(self.preferences), "notes": self.notes}


def _capability_matches(text: str, descriptions: list[dict[str, Any]]) -> list[str]:
    """Rank capabilities by lexical evidence in the request; no invented names."""
    words = set(re.findall(r"[a-z]{3,}", text.lower()))
    scored: list[tuple[float, str]] = []
    for item in descriptions:
        name = item["name"]
        blob = f"{name} {item.get('description', '')}".lower()
        tokens = set(re.findall(r"[a-z]{3,}", blob.replace("_", " ").replace(".", " ")))
        shared = words & tokens
        if not shared:
            continue
        score = len(shared) / max(len(tokens) ** 0.5, 1.0)
        if name.split(".")[0] in words:
            score += 0.25
        scored.append((score, name))
    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    return [name for score, name in scored[:3] if score >= 0.2]


class IntentAnalyzer:
    def __init__(self, store: Any, *, registry: Any = None, objectives: Any = None,
                 memory: Any = None, workspace: Any = None, gateway: Any = None,
                 resolver: ReferenceResolver | None = None, recall: Any = None):
        self.store = store
        self.registry = registry
        self.objectives = objectives if objectives is not None else getattr(store, "objectives", None)
        self.memory = memory if memory is not None else store.memory
        self.workspace = workspace
        self.gateway = gateway
        self.recall = recall
        self.resolver = resolver or ReferenceResolver(store, objectives=self.objectives,
                                                      memory=self.memory, workspace=self.workspace,
                                                      recall=recall)

    # ------------------------------------------------------------- state reads
    def _recent_context(self, session_id: str | None) -> dict[str, Any]:
        out: dict[str, Any] = {"last_user": None, "last_failure": None, "turn_number": 0}
        if not session_id:
            return out
        with self.store.read() as db:
            row = db.execute(
                "SELECT text FROM events WHERE session_id=? AND kind='message.received' "
                "ORDER BY id DESC LIMIT 1", (session_id,)).fetchone()
            out["last_user"] = row["text"] if row else None
            out["turn_number"] = int(db.execute(
                "SELECT COUNT(*) AS n FROM events WHERE session_id=? AND kind='message.received'",
                (session_id,)).fetchone()["n"])
            fail = db.execute(
                "SELECT capability, error_type FROM operations WHERE session_id=? "
                "AND status IN ('failed','interrupted') ORDER BY id DESC LIMIT 1",
                (session_id,)).fetchone()
            if fail:
                out["last_failure"] = dict(fail)
        return out

    def _preferences(self) -> dict[str, str]:
        try:
            return dict(self.memory.preferences())
        except Exception:  # noqa: BLE001
            return {}

    # ---------------------------------------------------------------- analysis
    def analyze(self, text: str, *, session_id: str | None = None,
                use_model: bool = False, privacy: str = "any") -> IntentAnalysis:
        text = (text or "").strip()
        if not text:
            raise ValueError("Cannot analyse an empty request")
        parsed = interpret(text)
        rule_intent = parsed.intent.value
        recent = self._recent_context(session_id)
        prefs = self._preferences()
        words = re.findall(r"[a-z]{3,}", text.lower())
        action = bool(_ACTION_VERBS.search(text))
        multi_step = bool(_MULTI_STEP.search(text)) or len(text.split()) > 22
        question = bool(_QUESTION_START.search(text)) or text.endswith("?")
        # "remember that the pump draws 2A" is self-contained: "that" is a complementizer
        # introducing the statement, not a reference to earlier state. Resolving it made the
        # most natural phrasing of a core command ask "which objective, file or earlier request
        # do you mean?" in the dashboard's Conversation view (found in Mission 013).
        self_contained_remember = rule_intent == "remember" and bool(parsed.slots.get("body"))
        # "forget that the pump draws 2A" names its target; "that" introduces the description.
        # Resolving it offered the memory *and* the request that created it, so the dashboard
        # asked "which one do you mean?" for a core command (Mission 014). A bare pronoun
        # ("forget it") must still be resolved.
        forget_body = str(parsed.slots.get("body") or "").strip()
        self_contained_forget = (rule_intent == "forget" and bool(forget_body)
                                 and not _BARE_REFERENCE.fullmatch(forget_body))
        self_contained = self_contained_remember or self_contained_forget
        reference = has_reference(text) and not self_contained
        resolution = self.resolver.resolve(text, session_id=session_id) if reference else None
        if self_contained:
            analysis_ignored_reference = True
        elif resolution is not None and resolution.kind == "unresolved" and not resolution.candidates \
                and _PLEONASTIC_IT.search(text) and not _STRONG_REFERENCE.search(text):
            # "what time is it" contains a pronoun that refers to nothing: the sentence is
            # self-contained. Asking "which 'it'?" would be pedantic, not careful.
            analysis_ignored_reference = True
            resolution = None
        else:
            analysis_ignored_reference = False

        if analysis_ignored_reference:
            signals_note = True
        else:
            signals_note = False
        analysis = IntentAnalysis(text=text, kind="chit_chat", goal=text, confidence=0.5,
                                  route="deterministic", rule_intent=rule_intent,
                                  slots=dict(parsed.slots), resolution=resolution,
                                  preferences={k: bounded(v, 120) for k, v in list(prefs.items())[:8]})
        analysis.signal("rule", rule_intent, "interpret", parsed.rule or "")
        analysis.signal("words", len(words), "request")
        analysis.signal("conversation_turn", recent["turn_number"], "conversation",
                        session_id or "no session")
        if recent["last_failure"]:
            analysis.signal("recent_failure", recent["last_failure"]["capability"], "operations",
                            str(recent["last_failure"]["error_type"]))
        if prefs:
            analysis.signal("preferences", len(prefs), "memory")
        if signals_note:
            if self_contained_remember:
                reason = "a remember statement is self-contained (stored as the owner stated it)"
            elif self_contained_forget:
                reason = "a forget request names its target; 'that' introduces the description"
            else:
                reason = "pronoun is pleonastic; the request is self-contained"
            analysis.signal("reference", "ignored", "resolver", reason)
        if resolution is not None:
            analysis.signal("reference", resolution.kind, "resolver",
                            resolution.target.label if resolution.target else (resolution.question or ""))

        unfinished = self._unfinished_count()
        if unfinished:
            analysis.signal("unfinished_objectives", unfinished, "objective_store")
        if self.recall is not None:
            try:
                counts = self.recall.stats()
                analysis.signal("memory_store", counts["by_kind"], "recall",
                                f"{counts['conflicts_open']} open conflict(s)")
                if counts["conflicts_open"]:
                    analysis.notes.append(
                        f"{counts['conflicts_open']} memory conflict(s) are unresolved; "
                        "answers that depend on them will say so.")
            except Exception:  # noqa: BLE001 - memory signals are advisory
                pass

        # --- routing ---------------------------------------------------------
        # A request phrased as a question ("could you ... ?") is only a question when it does
        # not ask for work. Polite, actionable requests are objectives.
        # An explicit "goal: ..." / "create a goal: ..." rule is an owner command, even when it
        # carries "; steps:" or an action verb ("create"): routing it to the rule-based objective
        # planner made the dashboard answer "no capability ... can pursue that objective as
        # worded" for a goal the kernel can create directly (Mission 013).
        explicit_goal = parsed.intent == Intent.GOAL_CREATE and parsed.rule in {"goal", "goal_plain"}
        asks_for_work = (bool(action) and (_POLITE_TASK.search(text) or multi_step)
                         and not explicit_goal)
        heuristic_question = parsed.rule == "question_heuristic"
        reference_objective = bool(resolution is not None and resolution.target is not None
                                   and resolution.target.kind == "objective")
        if (parsed.intent in _DETERMINISTIC_INTENTS or explicit_goal) and not asks_for_work \
                and not reference_objective:
            analysis.kind = "control" if parsed.intent in {Intent.APPROVE, Intent.DENY,
                                                           Intent.TASK_START, Intent.TASK_DONE,
                                                           Intent.TASK_BLOCK, Intent.FORGET} else "question"
            analysis.route = "deterministic"
            analysis.confidence = 0.95 if parsed.rule and parsed.rule != "question_heuristic" else 0.7
            if parsed.intent == Intent.RECALL and heuristic_question:
                analysis.kind = "question"
                analysis.route = "model" if self.gateway is not None else "deterministic"
        elif parsed.intent == Intent.RECALL and not asks_for_work:
            analysis.kind = "question"
            analysis.route = "model" if self.gateway is not None else "deterministic"
            analysis.confidence = 0.7 if heuristic_question else 0.95
        elif resolution is not None and resolution.kind in {"resolved", "ambiguous", "unresolved"}:
            analysis.kind = "reference_action"
            analysis.goal = _expand_goal(text, resolution)
            analysis.confidence = {"resolved": 0.85, "ambiguous": 0.45, "unresolved": 0.2}[resolution.kind]
            wants_action = action or _FINISH_OR_FIX(text) or resolution.kind == "resolved"
            analysis.route = ("objective" if wants_action
                              else ("model" if self.gateway is not None and question else "deterministic"))
        elif action and (multi_step or _POLITE_TASK.search(text)):
            analysis.kind = "objective"
            analysis.route = "objective"
            analysis.confidence = 0.8
        elif action:
            analysis.kind = "task"
            analysis.route = "objective" if self._capability_matches(text) else "model"
            analysis.confidence = 0.65
        elif question:
            analysis.kind = "question"
            analysis.route = "model" if self.gateway is not None else "deterministic"
            analysis.confidence = 0.6
        elif parsed.intent == Intent.CHAT:
            analysis.kind = "chit_chat"
            analysis.route = "model" if self.gateway is not None else "deterministic"
            analysis.confidence = 0.4  # the rule layer could not classify it; that is the honest value
            if recent["last_user"]:
                analysis.signal("follow_up", bounded(str(recent["last_user"]), 120), "conversation")
                analysis.notes.append("short follow-up in an existing conversation")

        # --- risk, reversibility, capabilities -------------------------------
        risk, reversibility = self._risk(text)
        matches = self._capability_matches(text)
        for name, pattern in REQUESTED_CAPABILITIES:
            if pattern.search(text) and name not in matches:
                matches.append(name)
                if name == "web.search":
                    risk = "network" if risk == "read" else risk
                elif name == "computer.ui" and risk == "read":
                    risk = "write"
        for placeholder, real in (("perception.ocr", "vision.ocr"),
                                  ("perception.analyze", "vision.describe")):
            if placeholder in matches and self._has_capability(real):
                matches = [m for m in matches if m != placeholder]
                if real not in matches:
                    matches.append(real)
                analysis.notes.append(f"{placeholder} is provided by {real}")
        if "web.search" in matches and self._has_capability("research.answer"):
            # Web search is provided *through* the research capability; the request needs the
            # capability that actually exists, not the placeholder name.
            if "research.answer" not in matches:
                matches.append("research.answer")
            matches = [m for m in matches if m != "web.search"]
            analysis.notes.append("web research is performed by research.answer")
        analysis.requires = matches
        analysis.missing = [m for m in matches if not self._has_capability(m)]
        if matches:
            analysis.signal("capabilities", matches, "registry")
        tool_risk = self._tool_risk(matches)
        if tool_risk and risk == "read":
            risk = tool_risk
        analysis.risk, analysis.reversibility = risk, reversibility
        analysis.needs_approval = risk in {"write", "dangerous"} or reversibility == "irreversible"

        # --- optional model disambiguation ----------------------------------
        if use_model and self.gateway is not None and analysis.confidence < 0.5 \
                and (analysis.route != "deterministic" or analysis.kind == "reference_action"):
            assisted = self._model_analysis(text, analysis, privacy=privacy)
            if assisted is not None:
                analysis.signal("model_classification", assisted.get("kind"), "model_gateway")
                analysis.kind = assisted["kind"]
                analysis.goal = assisted.get("goal") or analysis.goal
                analysis.confidence = max(analysis.confidence, float(assisted.get("confidence", 0.5)))
                analysis.notes.append("kind confirmed by model classification (schema-checked)")
        return analysis

    # ------------------------------------------------------------------ pieces
    def _unfinished_count(self) -> int:
        if self.objectives is None:
            return 0
        try:
            rows = self.objectives.list(limit=40)
        except Exception:  # noqa: BLE001
            return 0
        n = 0
        for row in rows:
            obj = row if isinstance(row, dict) else row.to_dict()
            if obj.get("status") not in {"completed", "cancelled", "expired"}:
                n += 1
        return n

    def _capability_matches(self, text: str) -> list[str]:
        if self.registry is None:
            return []
        try:
            return _capability_matches(text, self.registry.descriptions())
        except Exception:  # noqa: BLE001
            return []

    def _has_capability(self, name: str) -> bool:
        if self.registry is None:
            return False
        try:
            return self.registry.get(name) is not None
        except Exception:  # noqa: BLE001
            return False

    def _tool_risk(self, matches: list[str]) -> str | None:
        if self.registry is None:
            return None
        for name in matches:
            tool = self.registry.get(name)
            if tool is not None:
                return tool.risk
        return None

    @staticmethod
    def _risk(text: str) -> tuple[str, str]:
        lowered = text.lower()
        risk = "read"
        reversibility = "reversible"
        order = {"read": 0, "network": 1, "write": 2, "dangerous": 3}
        web_context = bool(re.search(r"\b(web|online|internet|url|http|site|page|download)\b", lowered))
        for verb, (verb_risk, verb_rev) in RISK_VERBS.items():
            if verb in {"search", "fetch", "browse", "download"} and not web_context:
                continue  # searching the local workspace is not a network action
            if re.search(rf"\b{re.escape(verb)}\b", lowered):
                if order[verb_risk] > order[risk]:
                    risk = verb_risk
                if verb_rev in {"irreversible", "external"}:
                    reversibility = verb_rev
        if re.search(r"\b(send|post|publish|email|message)\b", lowered):
            reversibility = "external"
        return risk, reversibility

    def _model_analysis(self, text: str, analysis: IntentAnalysis, *, privacy: str) -> dict[str, Any] | None:
        from .provider import ModelMessage, ModelRequest
        schema = {"type": "object", "required": ["kind", "confidence"],
                  "properties": {"kind": {"type": "string", "enum": list(KINDS)},
                                 "goal": {"type": "string", "maxLength": 400},
                                 "risk": {"type": "string", "enum": ["read", "write", "network", "dangerous"]},
                                 "confidence": {"type": "number", "minimum": 0, "maximum": 1}},
                  "additionalProperties": False}
        request = ModelRequest(
            system=("Classify one owner request for JARVIS. Reply with JSON only: "
                    '{"kind": one of ' + ", ".join(KINDS) + ', "goal": restated request, '
                    '"risk": read|write|network|dangerous, "confidence": 0..1}. '
                    "You are classifying, not executing; no other text."),
            messages=(ModelMessage("user", bounded(text, 600)
                                   + ("\nKnown signals: " + ", ".join(s.name for s in analysis.signals)
                                      if analysis.signals else "")),),
            max_output_tokens=200, temperature=0.0, purpose="interpret")
        result = self.gateway.complete_json(
            request, schema=schema,
            profile=TaskProfile.for_task("interpret", needs_json=True, privacy=privacy))
        if result.error or not isinstance(result.value, dict):
            analysis.notes.append(f"model classification unavailable ({result.error})")
            return None
        return result.value


_PLEONASTIC_IT = re.compile(r"\b(it)\b", re.I)
_BARE_REFERENCE = re.compile(r"(it|that|this|them|those|these|that one|this one|the one|the other)"
                             r"( please| now| instead)?", re.I)
_STRONG_REFERENCE = re.compile(r"\b(this|that|these|those|the other|the usual|continue|resume|finish|"
                               r"fix|the rest|better|optimi[sz]e|sort (this|that) out)\b", re.I)


def _FINISH_OR_FIX(text: str) -> bool:
    return bool(re.search(r"\b(continue|resume|finish|the usual|the other|do the rest|fix|"
                          r"make it better|optimize|optimise|sort this out)\b", text, re.I))


def _expand_goal(text: str, resolution: Resolution) -> str:
    if resolution.target is None:
        return text
    target = resolution.target
    return f"{text} [refers to {target.kind} {target.id}: {target.label}]"
