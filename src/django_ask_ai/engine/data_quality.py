"""Deterministic data-quality suggested-question packs — no LLM.

Built from introspection: nullable FKs / optional ownership fields, and
date fields that may be stale.
"""

from __future__ import annotations

from ..introspect.schema import ModelInfo, build_model_info


def data_quality_questions(model: type, *, max_total: int = 6) -> list[str]:
    """Auto-generate hygiene questions for one model."""
    info = build_model_info(model)
    return data_quality_questions_for_info(info, max_total=max_total)


def data_quality_questions_for_info(info: ModelInfo, *, max_total: int = 6) -> list[str]:
    noun = info.verbose_name or info.model_name
    out: list[str] = []

    for f in info.fields:
        if not f.is_relation or not f.related_model:
            continue
        # Any FK/O2O — useful hygiene ask across domains (nullable or not).
        out.append(f"How many {noun} have no {f.verbose_name or f.name}?")
        if len(out) >= max_total:
            return out

    # email / unique-looking identity fields → duplicate scan suggestion
    for f in info.fields:
        if f.internal_type in {"EmailField"} or f.name in {"email", "username", "slug"}:
            label = f.verbose_name or f.name
            out.append(f"Are there duplicate {label} values on {noun}?")
            break

    for f in info.fields:
        if f.internal_type in {"DateField", "DateTimeField"}:
            label = f.verbose_name or f.name
            out.append(f"How many {noun} have no recent {label} (older than 90 days)?")
            break

    seen: set[str] = set()
    deduped: list[str] = []
    for q in out:
        key = q.lower()
        if key not in seen:
            seen.add(key)
            deduped.append(q)
        if len(deduped) >= max_total:
            break
    return deduped
