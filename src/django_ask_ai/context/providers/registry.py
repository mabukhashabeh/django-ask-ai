"""Resolve and invoke CONTEXT_PROVIDERS from settings."""

from __future__ import annotations

import importlib
import logging
from typing import Any

from ...conf import ask_settings
from .base import ContextProvider, ContextSnippet

logger = logging.getLogger(__name__)

_CACHE: list[ContextProvider] | None = None


def reset_providers() -> None:
    global _CACHE
    _CACHE = None


def _load_one(entry: Any) -> ContextProvider | None:
    if isinstance(entry, str):
        path, options = entry, {}
    elif isinstance(entry, dict):
        path = entry.get("PROVIDER") or entry.get("provider")
        options = entry.get("OPTIONS") or entry.get("options") or {}
        if not path:
            return None
    else:
        return None
    module_path, _, cls_name = str(path).rpartition(".")
    if not module_path:
        return None
    try:
        mod = importlib.import_module(module_path)
        cls = getattr(mod, cls_name)
        return cls(**options) if options else cls()
    except Exception:  # noqa: BLE001
        logger.exception("Failed to load context provider %r", path)
        return None


def get_providers() -> list[ContextProvider]:
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    raw = list(ask_settings.CONTEXT_PROVIDERS or [])
    # Always include local docs when CONTEXT_DOCS is set and not already listed
    if ask_settings.CONTEXT_DOCS and not any(
        (isinstance(e, str) and e.endswith("LocalDocsProvider"))
        or (isinstance(e, dict) and str(e.get("PROVIDER") or "").endswith("LocalDocsProvider"))
        for e in raw
    ):
        raw = ["django_ask_ai.context.providers.docs.LocalDocsProvider", *raw]
    providers: list[ContextProvider] = []
    for entry in raw:
        inst = _load_one(entry)
        if inst is not None:
            providers.append(inst)
    _CACHE = providers
    return providers


def search_knowledge(
    question: str,
    *,
    scope: str,
    intent: str,
    limit: int | None = None,
) -> list[ContextSnippet]:
    """Query all providers that support this intent. Failures never abort the ask."""
    if intent not in {"knowledge", "decision"}:
        return []
    max_n = int(limit if limit is not None else ask_settings.KNOWLEDGE_MAX_SNIPPETS)
    out: list[ContextSnippet] = []
    for provider in get_providers():
        try:
            if not provider.supports(intent):
                continue
            hits = provider.search(question, scope=scope, intent=intent, limit=max_n)
            out.extend(hits or [])
        except Exception:  # noqa: BLE001
            logger.exception("Context provider %s failed", getattr(provider, "name", "?"))
    # de-dupe by title+url, keep highest score
    best: dict[tuple[str, str], ContextSnippet] = {}
    for s in out:
        key = (s.title, s.url)
        prev = best.get(key)
        if prev is None or s.score > prev.score:
            best[key] = s
    ranked = sorted(best.values(), key=lambda s: -s.score)
    return ranked[:max_n]
