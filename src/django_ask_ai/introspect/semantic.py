"""AI semantic model routing.

The intelligence — *which data models does this question concern?* — is an AI
decision, not a bag of lexical heuristics (no stopword lists, no stemmers, no
edit-distance typo tricks, no per-language affix stripping). On a large schema
the router asks the configured model to pick the relevant models from a compact
one-line-per-model catalog, then caches the choice by
``(schema hash, scope, normalized question)`` so every repeat is free.

Cost discipline:

* Small schemas (``<= TIER1_MAX_MODELS`` visible models) skip routing entirely —
  the answering model already sees them all, so a routing call would be waste.
* The catalog is one short line per model, and the pick is cached for days and
  invalidated automatically when migrations change the schema hash.
* Offline / test setups (no real provider, or ``ROUTER="lexical"``) fall back to
  a cheap deterministic scan so CI never needs a network.

This is the piece an external agent cannot cheaply replicate: it runs inside the
process, reads live ``_meta``, and turns a repeated question into a zero-token
lookup instead of paying full price every call.
"""

from __future__ import annotations

from datetime import timedelta

from ..conf import ask_settings
from .schema import ModelInfo, compute_schema_hash

ROUTE_JSON_SCHEMA: dict = {
    "type": "object",
    "properties": {"models": {"type": "array", "items": {"type": "string"}}},
    "required": ["models"],
}

_CACHE_TTL = timedelta(days=7)
_CATALOG_LIMIT = 400  # hard ceiling on catalog lines sent to the router


def _provider_is_live() -> bool:
    """True when the default backend is a real LLM (not the test stub)."""
    default = (ask_settings.BACKENDS or {}).get("default") or {}
    provider = str(default.get("PROVIDER", "")).lower()
    return provider not in ("", "deterministic")


def _should_use_ai(mode: str, n_models: int, ai_min: int) -> bool:
    if mode in ("lexical", "embeddings") or not _provider_is_live():
        # embeddings mode degrades to lexical until a vector backend is wired
        return False
    if mode == "ai":
        return True
    # "auto": only pay for AI routing once the schema is too big to hand over
    return n_models > ai_min


def _catalog(index: list[ModelInfo]) -> str:
    lines = []
    for info in index[:_CATALOG_LIMIT]:
        desc = (info.docstring or info.business_note or info.verbose_name or "").strip()
        lines.append(f"{info.label}: {desc}" if desc else info.label)
    return "\n".join(lines)


def _route_cache_key(scope_name: str, question: str, schema_hash: str) -> str:
    from ..models import AskLog

    normalized = " ".join((question or "").lower().split())
    return AskLog.hash_text(f"route|{scope_name}|{normalized}|{schema_hash}")


def _cache_get(key: str) -> list[str] | None:
    from ..cache_store import get_json

    entry = get_json("route", key)
    if not entry:
        return None
    labels = entry.get("labels")
    return list(labels) if isinstance(labels, list) else None


def _cache_set(key: str, labels: list[str], schema_hash: str) -> None:
    from ..cache_store import set_json

    set_json(
        "route",
        key,
        {"labels": labels, "schema_hash": schema_hash},
        timeout=int(_CACHE_TTL.total_seconds()),
    )


def _parse_labels(text: str) -> list[str]:
    from ..engine.outputs import extract_json

    try:
        data = extract_json(text)
    except Exception:  # noqa: BLE001 - unparseable route reply -> caller falls back
        return []
    models = data.get("models") if isinstance(data, dict) else None
    if not isinstance(models, list):
        return []
    return [str(m).strip() for m in models if str(m).strip()]


def _ai_route(
    question: str,
    index: list[ModelInfo],
    scope_name: str,
    max_models: int,
) -> list[ModelInfo] | None:
    """One cached LLM call selecting relevant models; None on any failure."""
    schema_hash = compute_schema_hash()
    key = _route_cache_key(scope_name, question, schema_hash)
    by_label = {info.label.lower(): info for info in index}

    cached = _cache_get(key)
    if cached is not None:
        picked = [by_label[lbl.lower()] for lbl in cached if lbl.lower() in by_label]
        if picked:
            return picked[:max_models]

    from ..providers.router import complete_for_task

    system = (
        "You route a user's question to the data models required to answer it. "
        "Choose only labels present in the catalog. Reply with JSON "
        '{"models": ["app_label.ModelName", ...]}, most relevant first, at most '
        f"{max_models}. If the question is general or nothing fits, reply "
        '{"models": []}.'
    )
    user = f"Catalog:\n{_catalog(index)}\n\nQuestion: {question}\nJSON:"
    try:
        response, _alias = complete_for_task(
            "route",
            system=system,
            user=user,
            json_schema=ROUTE_JSON_SCHEMA,
            max_tokens=200,
        )
    except Exception:  # noqa: BLE001 - provider down -> caller falls back
        return None

    labels = _parse_labels(response.text)
    picked = [by_label[lbl.lower()] for lbl in labels if lbl.lower() in by_label]
    if not picked:
        return None
    _cache_set(key, [p.label for p in picked], schema_hash)
    return picked[:max_models]


def select_models(
    question: str,
    index: list[ModelInfo],
    *,
    scope_name: str,
    max_models: int,
) -> list[ModelInfo]:
    """Return the models a question concerns, AI-first with a lexical fallback.

    ``index`` is already scope-filtered. The result is capped at ``max_models``
    and drives the detailed (Tier-1) context the answering model receives.
    """
    if not index:
        return []
    if len(index) <= max_models:
        return list(index)

    mode = str(ask_settings.ROUTER or "auto").lower()
    ai_min = int(ask_settings.ROUTE_AI_MIN_MODELS)
    if _should_use_ai(mode, len(index), ai_min):
        picked = _ai_route(question, index, scope_name, max_models)
        if picked:
            return picked

    # deterministic, zero-token fallback (offline / small-medium / AI abstained)
    from ..context.business import get_glossary
    from .router import route_question

    return route_question(question, index, max_models=max_models, glossary=get_glossary())
