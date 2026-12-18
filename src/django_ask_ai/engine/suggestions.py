"""Deterministic suggested questions — no LLM involved.

Two audiences, two shapes:

- ``suggest_for_model`` powers a single model's admin page. It is
  learning-first: it leads with "what is this?" and "what do the statuses
  mean?" so a non-technical person understands the model before counting
  rows, and it only shows metrics / certified questions that belong to
  *this* model.
- ``suggest_overview`` powers the project-wide API capabilities endpoint. It
  samples a couple of learning questions per model and then lists the whole
  governed-metric and certified-question catalogue — a "what can this project
  answer?" menu.

Everything is derived from host metadata (``_meta``, ``ask_business``,
``ask_context.py`` metrics, certified questions). The package never hardcodes
domain terms.
"""

from __future__ import annotations

from ..introspect.schema import ModelInfo


def _noun(info: ModelInfo) -> str:
    return info.verbose_name or info.model_name


def _definition_questions(info: ModelInfo) -> list[str]:
    """Plain-language "what is this / what do the values mean" questions.

    These are the questions that actually teach a newcomer the domain. We
    only offer "what is a X?" when the host has given the model a real
    description (``ask_business`` or a hand-written docstring) — otherwise
    the answer would just echo field types.
    """
    noun = _noun(info)
    out: list[str] = []
    if (info.business_note or "").strip() or (info.docstring or "").strip():
        out.append(f"What is a {noun}?")
    for f in info.fields:
        if f.choices:
            label = f.verbose_name or f.name
            # phrased so the pipeline focuses on this choices field and this
            # model (metadata renderer keys on the field label + model noun)
            out.append(f"What do the {label} values mean on {noun}?")
    return out


def _counting_questions(info: ModelInfo) -> list[str]:
    """Secondary, query-shaped questions once the newcomer has context."""
    noun = _noun(info)
    out: list[str] = [f"How many {noun} records are there?"]
    if any(f.internal_type in {"DateField", "DateTimeField"} for f in info.fields):
        out.append(f"How many {noun} records were created today?")
    for f in info.fields:
        if f.choices:
            label = f.verbose_name or f.name
            out.append(f"How many {noun} per {label}?")
    return out


def _data_quality_questions(info: ModelInfo) -> list[str]:
    from .data_quality import data_quality_questions_for_info

    return data_quality_questions_for_info(info, max_total=4)


def _metric_questions(info: ModelInfo) -> list[str]:
    """Governed metrics that belong to this model, phrased as questions."""
    from ..context.business import metrics_for_model

    out: list[str] = []
    for _name, meta in metrics_for_model(info.label, info.model_name).items():
        aliases = meta.get("aliases") or []
        label = aliases[0] if aliases else _name
        desc = meta.get("description") or label
        out.append(f"What is {label}? ({desc})")
    return out


def _certified_questions(model_label: str, limit: int) -> list[str]:
    """Human-certified questions targeted at this model."""
    try:
        from ..models import CertifiedQuestion

        rows = CertifiedQuestion.objects.filter(active=True, model_label=model_label).order_by(
            "-updated_at"
        )[:limit]
        return [r.question for r in rows]
    except Exception:  # noqa: BLE001 - migrations may not have run yet
        return []


def _dedupe(items: list[str], max_total: int) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for s in items:
        key = (s or "").strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(s.strip())
        if len(out) >= max_total:
            break
    return out


def suggest_for_model(model: type, *, max_total: int = 12) -> list[str]:
    """Learning-first, model-scoped suggestions for one admin page."""
    from ..introspect.schema import build_model_info

    info = build_model_info(model)
    ordered = (
        _definition_questions(info)
        + _certified_questions(info.label, limit=4)
        + _metric_questions(info)
        + _counting_questions(info)
        + _data_quality_questions(info)
    )
    return _dedupe(ordered, max_total)


def suggest_overview(
    infos: list[ModelInfo],
    *,
    max_per_model: int = 3,
    max_total: int = 20,
    metrics: dict[str, dict] | None = None,
) -> list[str]:
    """Project-wide "what can I ask?" menu for the API capabilities endpoint.

    ``metrics`` limits the metric chips (pass the caller's visible metrics);
    ``None`` lists every governed metric.
    """
    from ..context.business import get_metrics

    if metrics is None:
        metrics = get_metrics()

    suggestions: list[str] = []
    for info in infos:
        local = _definition_questions(info) + _counting_questions(info)
        suggestions.extend(local[:max_per_model])
        if len(suggestions) >= max_total:
            break

    for name, meta in metrics.items():
        aliases = meta.get("aliases") or [name]
        label = aliases[0] if aliases else name
        desc = meta.get("description") or name
        suggestions.append(f"What is {label}? ({desc})")
        if len(suggestions) >= max_total:
            break

    try:
        from ..models import CertifiedQuestion

        for row in CertifiedQuestion.objects.filter(active=True).order_by("-updated_at")[:10]:
            suggestions.append(row.question)
            if len(suggestions) >= max_total:
                break
    except Exception:  # noqa: BLE001 - migrations may not have run yet
        pass

    return _dedupe(suggestions, max_total)


# Backwards-compatible alias: the API previously called suggest_for_models.
def suggest_for_models(
    infos: list[ModelInfo],
    *,
    max_per_model: int = 3,
    max_total: int = 20,
    metrics: dict[str, dict] | None = None,
) -> list[str]:
    return suggest_overview(
        infos, max_per_model=max_per_model, max_total=max_total, metrics=metrics
    )
