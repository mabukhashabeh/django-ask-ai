"""Ephemeral state via Django's cache framework — no package-owned DB tables.

Used for aggregate-answer caching, AI route picks, and API conversation
sessions. Configure ``ASK_AI["CACHE_ALIAS"]`` to point at Redis/Memcached in
production; ``locmem`` is fine for dev/tests.
"""

from __future__ import annotations

from typing import Any

from django.core.cache import caches

from .conf import ask_settings


def _cache():
    return caches[str(ask_settings.CACHE_ALIAS)]


def _key(kind: str, key: str) -> str:
    return f"ask_ai:{kind}:{key}"


def get_json(kind: str, key: str) -> dict[str, Any] | None:
    """Return a cached dict payload, or ``None`` if missing/expired."""
    raw = _cache().get(_key(kind, key))
    return raw if isinstance(raw, dict) else None


def set_json(kind: str, key: str, payload: dict[str, Any], *, timeout: int) -> None:
    if timeout <= 0:
        return
    _cache().set(_key(kind, key), payload, timeout)


def delete(kind: str, key: str) -> None:
    _cache().delete(_key(kind, key))
