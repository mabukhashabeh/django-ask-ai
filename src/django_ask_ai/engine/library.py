"""Deterministic question library: certified questions + host metrics.

Matched asks skip the LLM translate stage and replay a frozen expression
through the existing validator/executor (still scoped and cost-gated).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from ..introspect.schema import compute_schema_hash

_STOP = frozenset(
    {
        "a",
        "an",
        "the",
        "is",
        "are",
        "was",
        "were",
        "of",
        "for",
        "to",
        "in",
        "on",
        "how",
        "many",
        "what",
        "which",
        "me",
        "please",
        "show",
        "give",
        "tell",
        "?",
    }
)


@dataclass(frozen=True)
class LibraryHit:
    """A frozen expression ready to replay."""

    expression: str
    source: str  # "certified" | "metric"
    name: str = ""
    description: str = ""


def match_certified(
    question: str,
    *,
    scope: str = "",
    model: type | None = None,
) -> LibraryHit | None:
    """Exact fingerprint match against active CertifiedQuestion rows."""
    from ..models import CertifiedQuestion

    norm = CertifiedQuestion.normalize_question(question)
    qs = CertifiedQuestion.objects.filter(active=True, question_norm=norm)
    if scope:
        qs = qs.filter(models_Q_scope(scope))
    label = ""
    if model is not None:
        label = f"{model._meta.app_label}.{model.__name__}"
        qs = qs.filter(models_Q_model(label))
    current_hash = compute_schema_hash()
    for row in qs.order_by("-updated_at")[:5]:
        if row.schema_hash and row.schema_hash != current_hash:
            continue
        if label and row.model_label and row.model_label != label:
            continue
        return LibraryHit(expression=row.expression, source="certified", name=str(row.pk))
    return None


def models_Q_scope(scope: str):
    from django.db.models import Q

    # empty scope on the row means "any scope"
    return Q(scope="") | Q(scope=scope)


def models_Q_model(label: str):
    from django.db.models import Q

    return Q(model_label="") | Q(model_label=label)


def match_metric(
    question: str,
    *,
    model: type | None = None,
) -> LibraryHit | None:
    """Literal alias-phrase match against host-defined ASK_CONTEXT metrics.

    Prefers the most specific alias. Generic totals never win when the question
    names a status/filter the metric ignores (e.g. cancelled).
    """
    from ..context.business import get_metrics, metrics_for_model

    if model is not None:
        label = f"{model._meta.app_label}.{model.__name__}"
        metrics = metrics_for_model(label, model.__name__)
    else:
        metrics = get_metrics()
    if not metrics:
        return None

    from .intent import looks_quantitative
    from .temporal import temporal_day

    q_lower = " ".join((question or "").lower().split())
    if not q_lower:
        return None
    q_tokens = {t.strip("?.!,") for t in q_lower.split()} - {""}
    content_q = q_tokens - _STOP
    quantitative = looks_quantitative(q_lower)
    day = temporal_day(q_lower)

    best: tuple[float, str, dict[str, Any]] | None = None
    for name, meta in metrics.items():
        aliases = list(meta.get("aliases") or [])
        aliases.append(name.replace("_", " "))
        expression = str(meta.get("expression") or "")
        haystack = " ".join(aliases + [expression, name]).lower()
        score = 0.0
        for alias in aliases:
            alias_str = " ".join(str(alias).strip().lower().split())
            if len(alias_str) < 3:
                continue
            alias_tokens = {t for t in alias_str.split() if t}
            content_alias = alias_tokens - _STOP

            phrase_hit = bool(re.search(r"(?<!\w)" + re.escape(alias_str) + r"(?!\w)", q_lower))
            bag_hit = bool(content_alias) and content_alias <= content_q
            if not phrase_hit and not bag_hit:
                continue

            if (
                day
                and day not in alias_str
                and "today" not in alias_str
                and "yesterday" not in alias_str
            ):
                continue
            # Short single-token aliases inside longer questions need a phrase hit
            # (or the token must be the whole host alias set for that metric).
            if (
                quantitative
                and len(content_alias) == 1
                and len(next(iter(content_alias))) < 8
                and len(content_q) > 2
                and not phrase_hit
            ):
                continue

            leftover = content_q - content_alias
            # Question adds filters the metric does not encode → skip
            if leftover and not all(tok in haystack for tok in leftover):
                continue

            coverage = len(content_alias) / max(len(content_q), 1)
            local = 10.0 + len(content_alias) * 3 + len(alias_str) * 0.02 + coverage * 25
            if phrase_hit:
                local += 4
            # Boost when leftover filter words appear in this metric's own haystack
            for tok in leftover:
                if tok in haystack:
                    local += 8
            score = max(score, local)
        if score > 0 and (best is None or score > best[0]):
            best = (score, name, meta)

    if best is None:
        return None
    _score, name, meta = best
    expression = str(meta.get("expression") or "").strip()
    if not expression:
        return None
    return LibraryHit(
        expression=expression,
        source="metric",
        name=name,
        description=str(meta.get("description") or ""),
    )


def drifted_certified_count() -> int:
    """How many active certified questions reference a stale schema hash."""
    from ..models import CertifiedQuestion

    current = compute_schema_hash()
    return (
        CertifiedQuestion.objects.filter(active=True)
        .exclude(schema_hash="")
        .exclude(schema_hash=current)
        .count()
    )
