"""Safe project registries: URLs, management commands, migrations, admin.

These answer project-structure questions ("what endpoints exist?",
"are migrations applied?") in pure Python — the LLM only ever picks which
registry to consult (``url_lookup`` / ``migration_check`` output types).
"""

from __future__ import annotations

from typing import Any


def list_urls() -> list[dict[str, str]]:
    """Flatten the project URLconf into [{pattern, name, view}]."""
    from django.urls import URLPattern, URLResolver, get_resolver

    entries: list[dict[str, str]] = []

    def walk(patterns: list[Any], prefix: str) -> None:
        for p in patterns:
            if isinstance(p, URLResolver):
                walk(p.url_patterns, prefix + str(p.pattern))
            elif isinstance(p, URLPattern):
                callback = p.callback
                view = getattr(callback, "view_class", None) or callback
                entries.append(
                    {
                        "pattern": prefix + str(p.pattern),
                        "name": p.name or "",
                        "view": f"{view.__module__}.{getattr(view, '__name__', repr(view))}",
                    }
                )

    walk(get_resolver().url_patterns, "/")
    return entries


def migration_status() -> dict[str, Any]:
    """Applied vs pending migrations per app."""
    from django.db import connections
    from django.db.migrations.executor import MigrationExecutor

    from ..conf import ask_settings

    connection = connections[ask_settings.DATABASE_ALIAS]
    executor = MigrationExecutor(connection)
    plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
    applied = executor.loader.applied_migrations
    return {
        "applied_count": len(applied),
        "pending": [f"{app}.{name}" for (app, name), _backwards in plan],
        "is_synced": not plan,
    }


def list_management_commands() -> list[str]:
    from django.core.management import get_commands

    return sorted(get_commands())


def list_admin_models() -> list[str]:
    from django.contrib import admin

    return sorted(m._meta.label for m in admin.site._registry)


def redacted_settings() -> dict[str, Any]:
    """Explicit allowlist reader with pattern-based redaction, recursive."""
    from django.conf import settings as dj

    from ..conf import ask_settings

    patterns = [p.upper() for p in ask_settings.REDACT_SETTINGS_PATTERNS]

    def redact(key: str, value: Any) -> Any:
        if any(p in key.upper() for p in patterns):
            return "[redacted]"
        if isinstance(value, dict):
            return {k: redact(str(k), v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [redact(key, v) for v in value]
        return value

    allowlist = [
        "DEBUG",
        "TIME_ZONE",
        "LANGUAGE_CODE",
        "USE_TZ",
        "INSTALLED_APPS",
        "MIDDLEWARE",
        "DATABASES",
        "CACHES",
        "ALLOWED_HOSTS",
    ]
    result: dict[str, Any] = {}
    for key in allowlist:
        if hasattr(dj, key):
            result[key] = redact(key, getattr(dj, key))
    return result
