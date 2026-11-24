"""Which governed metrics a scope may see.

A metric from ``ASK_CONTEXT["metrics"]`` is shown to a caller (clarify
topics, the prompt's metrics block, capability suggestions) only when the
caller could run it: its model is visible in the resolved scope and its
expression references no field the scope or agent profile excludes.
Otherwise its name and description would tell the caller that, for example,
a "revenue" figure exists over ``Order.total`` even though ``total`` is
hidden from them. The validator already refuses running such a metric; this
keeps it from being advertised.
"""

from __future__ import annotations

import ast
import re
from typing import Any

_MANAGER_RE = re.compile(r"\b([A-Z]\w*)\.objects\b")


def _field_segments(expression: str) -> set[str] | None:
    """Every name the expression uses as a field path segment.

    Covers keyword lookups (``total__gt=1``) and positional string arguments
    (``Sum("total")``, ``F("total")``, ``values_list("total")``). Values of
    keyword arguments (``status="paid"``) are data, not field references.
    Returns ``None`` when the expression does not parse.
    """
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError:
        return None
    segments: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        for kw in node.keywords:
            if kw.arg:
                segments.update(kw.arg.split("__"))
        for arg in node.args:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                segments.update(arg.value.lstrip("-").split("__"))
    return segments


def _metric_model_names(meta: dict) -> set[str]:
    """Lower-cased model labels/names the metric belongs to."""
    declared = str(meta.get("model") or "").strip().lower()
    if declared:
        return {declared}
    return {m.lower() for m in _MANAGER_RE.findall(str(meta.get("expression") or ""))}


def metric_is_visible(meta: dict, scope: Any, visible: list | None = None) -> bool:
    """True when ``scope`` could run this metric without touching hidden data."""
    infos = visible if visible is not None else scope.visible_index()
    known = {i.label.lower() for i in infos} | {i.model_name.lower() for i in infos}
    models = _metric_model_names(meta)
    if models and not models <= known:
        return False
    segments = _field_segments(str(meta.get("expression") or ""))
    if segments is None:
        return False
    return not (segments & scope.excluded_field_names())


def visible_metrics(scope: Any, metrics: dict[str, dict] | None = None) -> dict[str, dict]:
    """The subset of governed metrics ``scope`` may see, in their original order."""
    if metrics is None:
        from .business import get_metrics

        metrics = get_metrics()
    if scope is None:
        return metrics
    infos = scope.visible_index()
    return {name: meta for name, meta in metrics.items() if metric_is_visible(meta, scope, infos)}
