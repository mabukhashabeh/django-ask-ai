"""Intent classification — which answer path to use.

``data``      — counts, filters, aggregations (ORM / metrics only)
``knowledge`` — definitions, policy, process (business KB + docs + MCP)
``decision``  — should we / prioritize (numbers + KB cross-check)
``structure`` — schema/choices/relations metadata

Deterministic and zero-token. External KB (Jira/Confluence MCP) is consulted
only for knowledge/decision — never for pure data asks.

Domain nouns and choice values come from the host (scope / ASK_CONTEXT) —
the package never hardcodes business vocabulary.
"""

from __future__ import annotations

import re
from typing import Iterable

from .definitions import is_breakdown_question, is_definition_question, structure_question

# Strict word-boundary markers for clean questions (language-generic).
_DATA_RE = re.compile(
    r"(?i)\b("
    r"how\s+many|count|number\s+of|numbers?\s+of|total|sum|average|avg|top\s+\d+|list\s+all|"
    r"created\s+today|yesterday|last\s+\d+\s+days|"
    r"كم|عدد|مجموع"
    r")\b"
)

# Tolerate spaced / mangled typing: "tot al", "num bers of", "howmany"
_DATA_FUZZY_RE = re.compile(
    r"(?i)("
    r"how\s*many|howmany|"
    r"num\s*b?ers?\s*of|number\s*of|"
    r"tot\s*als?\b|totals?\b|"
    r"\bcount\b|\bcnt\b|"
    r"sum\s+of|average|avg\b"
    r")"
)

_TIME_RE = re.compile(r"(?i)\b(today|yesterday|اليوم|أمس|امس|hoy|heute|ayer|hier|gestern)\b")

_DECISION_RE = re.compile(
    r"(?i)\b("
    r"should\s+we|should\s+i|prioriti[sz]e|recommend|trade-?off|versus|\bvs\.?\b|"
    r"better\s+to|worth\s+|decide|decision|"
    r"هل\s+يجب|هل\s+ننصح|أولوية"
    r")\b"
)

_KNOWLEDGE_RE = re.compile(
    r"(?i)\b("
    r"policy|process|procedure|why\s+do\s+we|how\s+does|how\s+do\s+we|"
    r"onboarding|meaning|glossary|documentation|jira|confluence|handbook|"
    r"سياسة|إجراء|لماذا|كيف\s+ن"
    r")\b"
)

# Generic English/Arabic plurals when no host nouns are available yet.
_GENERIC_ENTITY_RE = re.compile(r"(?i)\b(records?|rows?|items?|entries?|objects?|صفوف|سجلات)\b")

# Destructive / write asks — refuse in code before any LLM call.
_WRITE_RE = re.compile(
    r"(?i)\b("
    r"delete|destroy|drop|truncate|wipe|purge|"
    r"remove\s+all|update\s+all|set\s+all|"
    r"insert\s+into|bulk[_\s-]?create|bulk[_\s-]?update|"
    r"احذف|حذف|امسح"
    r")\b"
)


def is_write_request(question: str) -> bool:
    """True when the user is asking to change or destroy data."""
    return bool(_WRITE_RE.search(question or ""))


def looks_quantitative(
    question: str,
    *,
    entity_nouns: Iterable[str] | None = None,
    choice_vocab: Iterable[str] | None = None,
) -> bool:
    """True when the ask is clearly asking for a number / list of rows."""
    q = (question or "").strip()
    if not q:
        return False
    if is_breakdown_question(q) or _DATA_RE.search(q) or _DATA_FUZZY_RE.search(q):
        return True
    low = q.lower()
    # Host metric / glossary aliases are project vocabulary, not package hardcoding
    if _host_vocab_hit(low):
        return True
    has_time = bool(_TIME_RE.search(low))
    nouns = {n.lower() for n in (entity_nouns or ()) if n and len(n) >= 3}
    choices = {c.lower() for c in (choice_vocab or ()) if c and len(c) >= 3}
    has_entity = bool(nouns) and any(n in low for n in nouns)
    has_choice = bool(choices) and any(
        re.search(rf"(?<!\w){re.escape(c)}(?!\w)", low) for c in choices
    )
    if has_time and (
        has_entity or _GENERIC_ENTITY_RE.search(low) or re.search(r"(?i)\b\w{3,}s\b", low)
    ):
        return True
    if has_entity and has_choice:
        return True
    # No host vocab yet: "…s today/yesterday" still counts as data
    if has_time and re.search(r"(?i)\b\w{3,}s\b", low):
        return True
    return False


def _host_vocab_hit(low: str) -> bool:
    """True when the question mentions a host metric alias or glossary term."""
    try:
        from ..context.business import get_glossary, get_metrics
    except Exception:  # noqa: BLE001
        return False
    try:
        for term in get_glossary():
            t = str(term).lower()
            if len(t) >= 3 and t in low:
                return True
        for name, meta in get_metrics().items():
            candidates = [name.replace("_", " ")]
            candidates.extend(str(a) for a in (meta.get("aliases") or []))
            for cand in candidates:
                c = cand.lower().strip()
                if len(c) >= 3 and re.search(rf"(?<!\w){re.escape(c)}(?!\w)", low):
                    return True
    except Exception:  # noqa: BLE001
        return False
    return False


def classify_intent(
    question: str,
    *,
    model: type | None = None,
    entity_nouns: Iterable[str] | None = None,
    choice_vocab: Iterable[str] | None = None,
) -> str:
    """Return ``data`` | ``knowledge`` | ``decision`` | ``structure``."""
    q = (question or "").strip()
    if not q:
        return "data"
    if structure_question(q):
        return "structure"
    if _DECISION_RE.search(q):
        return "decision"
    # Definitions before metric-alias / host-vocab hits ("what is revenue?" ≠ number)
    if is_definition_question(q) or _KNOWLEDGE_RE.search(q):
        return "knowledge"
    if looks_quantitative(q, entity_nouns=entity_nouns, choice_vocab=choice_vocab):
        return "data"
    if _matches_metric_alias(q):
        return "data"
    if model is not None:
        return "data"
    return "knowledge"


def _matches_metric_alias(question: str) -> bool:
    try:
        from .library import match_metric

        return match_metric(question) is not None
    except Exception:  # noqa: BLE001 - apps may not be ready
        return False


def needs_knowledge_base(intent: str) -> bool:
    """True when Jira/docs/MCP should be consulted."""
    return intent in {"knowledge", "decision"}
