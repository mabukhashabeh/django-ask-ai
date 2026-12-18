"""Business context: glossary, rules, and routed documentation chunks.

Merge order (later wins): model help_text -> ask_business -> app ASK_CONTEXT
-> CONTEXT_DOCS chunks. App-level ``ask_context.py`` modules exposing an
``ASK_CONTEXT`` dict are autodiscovered at startup.
"""

from __future__ import annotations

import importlib
from pathlib import Path

from django.apps import apps as django_apps

from ..conf import ask_settings

_APP_CONTEXTS: dict[str, dict] = {}
_DOC_CHUNKS: list[tuple[str, str]] | None = None  # (heading, body)


def autodiscover_ask_context() -> None:
    """Import <app>.ask_context for every installed app, collecting ASK_CONTEXT."""
    _APP_CONTEXTS.clear()
    for app_config in django_apps.get_app_configs():
        module_name = f"{app_config.name}.ask_context"
        try:
            module = importlib.import_module(module_name)
        except ImportError:
            continue
        context = getattr(module, "ASK_CONTEXT", None)
        if isinstance(context, dict):
            _APP_CONTEXTS[app_config.label] = context


def get_glossary() -> dict[str, str]:
    """Merged glossary across all apps."""
    glossary: dict[str, str] = {}
    for context in _APP_CONTEXTS.values():
        glossary.update(context.get("glossary", {}))
    return glossary


def get_rules() -> list[str]:
    rules: list[str] = []
    for context in _APP_CONTEXTS.values():
        rules.extend(context.get("rules", []))
    return rules


def get_metrics() -> dict[str, dict]:
    """Merged governed metrics across all apps.

    Each metric: ``{description, expression, aliases?}``. Later apps win on
    name collision. Host projects own the vocabulary — the package never
    hardcodes domain terms.
    """
    metrics: dict[str, dict] = {}
    for context in _APP_CONTEXTS.values():
        raw = context.get("metrics") or {}
        if not isinstance(raw, dict):
            continue
        for name, meta in raw.items():
            if not isinstance(meta, dict):
                continue
            expression = str(meta.get("expression") or "").strip()
            if not expression:
                continue
            aliases = meta.get("aliases") or [name]
            if isinstance(aliases, str):
                aliases = [aliases]
            metrics[str(name)] = {
                "description": str(meta.get("description") or name),
                "expression": expression,
                "aliases": [str(a) for a in aliases if str(a).strip()],
                # optional: host may scope a metric to one model so that
                # suggestion chips stay relevant per admin page.
                "model": str(meta.get("model") or "").strip(),
            }
    return metrics


def metrics_for_model(label: str, model_name: str) -> dict[str, dict]:
    """Metrics that belong to one model.

    A metric belongs to a model when it declares a matching ``model`` key
    (``"app_label.ModelName"`` or ``"ModelName"``), or — when it declares
    none — when its expression queries that model's manager
    (``ModelName.objects``). This keeps per-page chips on-topic without the
    host having to annotate every metric.
    """
    label_l = (label or "").lower()
    name_l = (model_name or "").lower()
    manager_ref = f"{model_name}.objects"
    out: dict[str, dict] = {}
    for key, meta in get_metrics().items():
        declared = (meta.get("model") or "").lower()
        if declared:
            if declared in {label_l, name_l}:
                out[key] = meta
        elif model_name and manager_ref in (meta.get("expression") or ""):
            out[key] = meta
    return out


def render_metrics_block(metrics: dict[str, dict] | None = None) -> str:
    """Compact prompt section listing governed metrics (all, or the given subset)."""
    if metrics is None:
        metrics = get_metrics()
    if not metrics:
        return ""
    lines = ["governed metrics (prefer these over inventing queries):"]
    for name, meta in sorted(metrics.items()):
        aliases = ", ".join(meta.get("aliases") or [name])
        lines.append(f"- {name}: {meta.get('description')} [aliases: {aliases}]")
    return "\n".join(lines)


def _load_doc_chunks() -> list[tuple[str, str]]:
    """Split CONTEXT_DOCS markdown files by heading into <=400-token chunks."""
    global _DOC_CHUNKS
    if _DOC_CHUNKS is not None:
        return _DOC_CHUNKS

    chunks: list[tuple[str, str]] = []
    for doc_path in ask_settings.CONTEXT_DOCS:
        path = Path(doc_path)
        if not path.exists():
            continue
        heading = path.stem
        body_lines: list[str] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("#"):
                if body_lines:
                    chunks.append((heading, "\n".join(body_lines).strip()))
                    body_lines = []
                heading = line.lstrip("# ").strip() or heading
            else:
                body_lines.append(line)
        if body_lines:
            chunks.append((heading, "\n".join(body_lines).strip()))

    # cap each chunk at roughly 400 tokens (~1600 chars)
    _DOC_CHUNKS = [(h, b[:1600]) for h, b in chunks if b]
    return _DOC_CHUNKS


def invalidate_doc_cache() -> None:
    global _DOC_CHUNKS
    _DOC_CHUNKS = None


def route_doc_chunks(question: str, *, max_chunks: int = 3) -> list[tuple[str, str]]:
    """Lexically pick doc chunks relevant to the question."""
    from ..introspect.router import tokenize

    q_tokens = set(tokenize(question))
    if not q_tokens:
        return []
    scored = []
    for heading, body in _load_doc_chunks():
        chunk_tokens = set(tokenize(heading)) | set(tokenize(body[:600]))
        score = len(q_tokens & chunk_tokens)
        if score > 0:
            scored.append((score, heading, body))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [(h, b) for _s, h, b in scored[:max_chunks]]
