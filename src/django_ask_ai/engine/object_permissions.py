"""Object-level permissions for generated expressions (opt-in).

``REQUIRE_VIEW_PERMISSION`` answers "may this user read the model at all?".
Object permissions answer "which rows of it?", and most projects already
encode that somewhere: django-guardian's per-object grants, a manager method,
a ``django-rules`` predicate turned into a queryset filter.

``ASK_AI["OBJECT_PERMISSIONS"] = {"models": [...], "filter": "dotted.path"}``
reuses that code instead of re-describing it in a scope:

* every ``<Model>.objects`` of a listed model, at the root or nested in an
  argument, is passed through ``filter(user, queryset)`` before it is used;
* a lookup path that hops into a listed model from another model is refused
  (``matched_pattern="object-permission-join"``), because a join reads the
  related rows without going through the filter. Only the foreign-key column
  stored on the current row is allowed (``customer``, ``customer__in``,
  ``customer__isnull``, ``customer__pk``); to ask about the related rows, use
  a nested queryset (``customer__in=Customer.objects.filter(...)``), which is
  filtered.

Calls without a user (trusted in-process code) are not filtered, matching
the view-permission check.
"""

from __future__ import annotations

import ast
from collections.abc import Callable
from functools import lru_cache
from typing import Any

from django.apps import apps
from django.core.exceptions import FieldDoesNotExist
from django.db.models import QuerySet
from django.utils.module_loading import import_string

from ..conf import ask_settings
from ..exceptions import AskConfigError, AskValidationError
from .validator import _PATH_CALLABLES, _PATH_KWARG_METHODS, _PATH_STR_METHODS

# what may follow a forward FK into a guarded model: the FK column itself
_FK_COLUMN_KWARG_TAILS = (
    (),
    ("exact",),
    ("in",),
    ("isnull",),
    ("pk",),
    ("id",),
    ("pk", "in"),
    ("id", "in"),
)
_FK_COLUMN_STR_TAILS = ((), ("pk",), ("id",))


def _config() -> dict[str, Any]:
    return ask_settings.OBJECT_PERMISSIONS or {}


def guarded_models() -> frozenset[type]:
    """Models listed under OBJECT_PERMISSIONS["models"] (empty when off)."""
    return frozenset(apps.get_model(label) for label in _config().get("models", ()))


@lru_cache(maxsize=8)
def _load_filter(path: str) -> Callable[[Any, QuerySet], QuerySet]:
    try:
        return import_string(path)
    except ImportError as exc:
        raise AskConfigError(
            f'ASK_AI["OBJECT_PERMISSIONS"]["filter"] cannot be imported: {path!r}.'
        ) from exc


def is_active(user: Any) -> bool:
    return user is not None and bool(_config())


def apply_object_filter(queryset: QuerySet, user: Any) -> QuerySet:
    """Pass a listed model's queryset through the project's filter callable."""
    if not is_active(user) or queryset.model not in guarded_models():
        return queryset
    filtered = _load_filter(_config()["filter"])(user, queryset)
    if not isinstance(filtered, QuerySet) or filtered.model is not queryset.model:
        raise AskConfigError(
            'ASK_AI["OBJECT_PERMISSIONS"]["filter"] must return a queryset '
            "of the model it was given."
        )
    return filtered


def _paths(tree: ast.AST) -> list[tuple[str, bool]]:
    """(path, is_filter_kwarg) for every lookup path in the expression."""
    found: list[tuple[str, bool]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        if name in _PATH_KWARG_METHODS or name == "Q":
            found.extend((kw.arg, True) for kw in node.keywords if kw.arg)
        if name in _PATH_STR_METHODS or name in _PATH_CALLABLES:
            for arg in node.args:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    found.append((arg.value.lstrip("-"), False))
    return found


def _guarded_hop(model: type, path: str, is_kwarg: bool, guarded: frozenset[type]) -> type | None:
    """The guarded model a path joins into (reading more than the FK column), else None."""
    parts = path.split("__")
    current = model
    for index, part in enumerate(parts):
        try:
            field = current._meta.get_field(part)  # type: ignore[attr-defined]
        except FieldDoesNotExist:
            return None
        target = getattr(field, "related_model", None)
        if not getattr(field, "is_relation", False) or target is None:
            return None
        if target in guarded:
            forward = field.concrete and (field.many_to_one or field.one_to_one)
            tail = tuple(parts[index + 1 :])
            allowed = _FK_COLUMN_KWARG_TAILS if is_kwarg else _FK_COLUMN_STR_TAILS
            return None if forward and tail in allowed else target
        current = target
    return None


def refuse_guarded_joins(tree: ast.AST, allowed_models: dict[str, type], user: Any) -> None:
    """Refuse lookup paths that read a guarded model's rows through a join."""
    if not is_active(user):
        return
    guarded = guarded_models()
    if not guarded:
        return
    from .permissions import _root_models

    roots = _root_models(tree, allowed_models)
    for path, is_kwarg in _paths(tree):
        for root in roots:
            target = _guarded_hop(root, path, is_kwarg, guarded)
            if target is not None:
                name = target.__name__
                raise AskValidationError(
                    f"{name} rows are limited by object permissions, so they cannot be "
                    f"read through a join from {root.__name__}. Ask about {name} directly "
                    f"or filter with {name}.objects.filter(...) instead.",
                    matched_pattern="object-permission-join",
                )
