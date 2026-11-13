"""Ready-made filters for ``ASK_AI["OBJECT_PERMISSIONS"]["filter"]``.

A filter is any callable ``(user, queryset) -> queryset`` that returns the
rows the user may see. Point the setting at one of these, or at your own.
"""

from __future__ import annotations

from typing import Any

from django.db.models import QuerySet


def guardian_filter(user: Any, queryset: QuerySet) -> QuerySet:
    """Rows the user can view under django-guardian object permissions.

    Uses ``guardian.shortcuts.get_objects_for_user`` with the model's
    ``view_<model>`` permission. A user who holds the model-wide permission
    (``accept_global_perms``) sees every row, as in guardian itself.
    """
    try:
        from guardian.shortcuts import get_objects_for_user
    except ImportError as exc:  # pragma: no cover - depends on the extra
        raise ImportError(
            'guardian_filter needs django-guardian: pip install "django-ask-ai[guardian]".'
        ) from exc
    meta = queryset.model._meta
    return get_objects_for_user(
        user,
        f"{meta.app_label}.view_{meta.model_name}",
        klass=queryset,
        accept_global_perms=True,
    )
