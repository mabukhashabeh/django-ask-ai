"""Ready-made filters for ``ASK_AI["OBJECT_PERMISSIONS"]["filter"]``.

A filter is any callable ``(user, queryset) -> queryset`` that returns the
rows the user may see. Point the setting at one of these, or at your own.

* ``guardian_filter``: django-guardian per-object grants.
* ``backend_filter``: asks your authentication backends, through an optional
  ``filter_queryset(user, perm, queryset)`` method next to ``has_perm``.
"""

from __future__ import annotations

from typing import Any

from django.db.models import Q, QuerySet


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


def backend_filter(user: Any, queryset: QuerySet) -> QuerySet:
    """Rows the user can view, as decided by the project's auth backends.

    Django has no standard hook for "which rows may this user see", so this
    adapter defines a small one: a backend in ``AUTHENTICATION_BACKENDS`` may
    implement ``filter_queryset(user, perm, queryset) -> queryset`` next to
    ``has_perm``. It is called with ``perm = "<app>.view_<model>"``. As with
    ``has_perm``, a row is visible when any backend allows it.

    Inactive users see no rows; active superusers see all rows (Django's
    ``has_perm`` rules). If no backend defines ``filter_queryset``, the call
    raises ``AskConfigError`` rather than silently showing every row.
    """
    from django.contrib.auth import get_backends

    from .exceptions import AskConfigError

    if not getattr(user, "is_active", False):
        return queryset.none()
    if getattr(user, "is_superuser", False):
        return queryset
    meta = queryset.model._meta
    perm = f"{meta.app_label}.view_{meta.model_name}"
    allowed: list[QuerySet] = []
    for backend in get_backends():
        method = getattr(backend, "filter_queryset", None)
        if method is None:
            continue
        rows = method(user, perm, queryset)
        if not isinstance(rows, QuerySet) or rows.model is not queryset.model:
            raise AskConfigError(
                f"{type(backend).__name__}.filter_queryset must return a queryset of "
                f"{meta.label}."
            )
        allowed.append(rows)
    if not allowed:
        raise AskConfigError(
            "backend_filter: no backend in AUTHENTICATION_BACKENDS defines "
            "filter_queryset(user, perm, queryset)."
        )
    if len(allowed) == 1:
        return allowed[0]
    any_backend = Q()
    for rows in allowed:
        any_backend |= Q(pk__in=rows.values("pk"))
    return queryset.filter(any_backend)
