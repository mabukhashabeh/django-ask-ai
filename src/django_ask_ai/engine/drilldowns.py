"""Zero-token "Why?" drill-downs from schema introspection.

After an aggregate answer, offer deterministic follow-ups — breakdown by each
``choices`` field and by month on each date field — without calling the LLM.
"""

from __future__ import annotations

from typing import Any

from ..introspect.schema import build_model_info


def suggest_drilldowns(
    model: type,
    question: str,
    payload: Any,
    *,
    max_total: int = 6,
) -> list[str]:
    """Follow-up questions for a numeric / aggregate answer.

    Skips when the payload is not aggregate-shaped, or the question already
    looks like a breakdown ("per status", "by month").
    """
    if not _is_aggregate_payload(payload):
        return []
    q_lower = (question or "").lower()
    if any(marker in q_lower for marker in (" per ", " by ", "لكل", "حسب")):
        return []

    info = build_model_info(model)
    noun = info.verbose_name or info.model_name
    out: list[str] = []

    for f in info.fields:
        if f.choices:
            label = f.verbose_name or f.name
            out.append(f"How many {noun} per {label}?")
        if len(out) >= max_total:
            return out

    for f in info.fields:
        if f.internal_type in {"DateField", "DateTimeField"}:
            label = f.verbose_name or f.name
            out.append(f"How many {noun} per month by {label}?")
        if len(out) >= max_total:
            break

    return out[:max_total]


def _is_aggregate_payload(payload: Any) -> bool:
    if isinstance(payload, (int, float)):
        return True
    if isinstance(payload, dict):
        # aggregate() dict or collapsed count
        if "row_count" in payload:
            return True
        return all(isinstance(v, (int, float, str, type(None))) for v in payload.values())
    return False
