"""Build the capabilities payload for API and admin (DRF-optional)."""

from __future__ import annotations

from typing import Any


def build_capabilities(user: Any) -> dict[str, Any]:
    """Return scope + topics + suggestion chips for the requesting user."""
    from ..context.metric_visibility import visible_metrics
    from ..context.scopes import resolve_scope_for_user
    from ..engine.suggestions import suggest_for_models

    scope = resolve_scope_for_user(user)
    visible = scope.visible_index()
    return {
        "scope": scope.name,
        "description": scope.description,
        "data_mode": scope.data_mode,
        "topics": [{"model": i.label, "about": i.docstring or i.verbose_name} for i in visible],
        "suggestions": suggest_for_models(visible, metrics=visible_metrics(scope)),
    }
