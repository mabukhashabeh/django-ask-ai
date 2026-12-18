"""Django view permissions for generated expressions (on by default).

With ``ASK_AI["REQUIRE_VIEW_PERMISSION"] = True`` (the default) the user needs
``<app_label>.view_<model_name>`` for every model an expression touches:

* each ``<Model>.objects`` root, including querysets nested in arguments;
* each model reached through a relation hop in a lookup path
  (``customer__country`` touches ``Customer``).

Scopes still decide what is visible; this adds Django's own permission
system on top. Calls without a user (trusted in-process code) are not
checked, the same way they resolve to the ``default`` scope.
"""

from __future__ import annotations

import ast
from typing import Any

from django.core.exceptions import FieldDoesNotExist

from ..conf import ask_settings
from ..exceptions import AskPermissionError
from .validator import _PATH_CALLABLES, _PATH_KWARG_METHODS, _PATH_STR_METHODS


def _root_models(tree: ast.AST, allowed_models: dict[str, type]) -> list[type]:
    found: list[type] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and node.attr == "objects"
            and isinstance(node.value, ast.Name)
            and node.value.id in allowed_models
        ):
            model = allowed_models[node.value.id]
            if model not in found:
                found.append(model)
    return found


def _lookup_paths(tree: ast.AST) -> set[str]:
    paths: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        if name in _PATH_KWARG_METHODS or name == "Q":
            paths.update(kw.arg for kw in node.keywords if kw.arg)
        if name in _PATH_STR_METHODS or name in _PATH_CALLABLES:
            for arg in node.args:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    paths.add(arg.value.lstrip("-"))
    return paths


def _related_models(model: type, path: str) -> list[type]:
    """Models reached by following ``path`` from ``model`` (lookups stop it)."""
    reached: list[type] = []
    current = model
    for part in path.split("__"):
        try:
            field = current._meta.get_field(part)  # type: ignore[attr-defined]
        except FieldDoesNotExist:
            break
        target = getattr(field, "related_model", None)
        if not getattr(field, "is_relation", False) or target is None:
            break
        reached.append(target)
        current = target
    return reached


def models_touched(tree: ast.AST, allowed_models: dict[str, type]) -> list[type]:
    """Every model an expression reads: roots, nested querysets, relation hops.

    Each lookup path is followed from every root model it could apply to; a
    path that resolves on more than one root counts for all of them (so an
    ambiguity can only add a required permission, never drop one).
    """
    touched = _root_models(tree, allowed_models)
    for path in sorted(_lookup_paths(tree)):
        for root in list(touched):
            for model in _related_models(root, path):
                if model not in touched:
                    touched.append(model)
    return touched


def check_view_permissions(tree: ast.AST, allowed_models: dict[str, type], user: Any) -> None:
    """Raise AskPermissionError when the setting is on and a permission is missing."""
    if not ask_settings.REQUIRE_VIEW_PERMISSION or user is None:
        return
    missing = sorted(
        model._meta.label  # type: ignore[attr-defined]
        for model in models_touched(tree, allowed_models)
        if not user.has_perm(
            f"{model._meta.app_label}.view_{model._meta.model_name}"  # type: ignore[attr-defined]
        )
    )
    if missing:
        raise AskPermissionError(
            f"You do not have permission to view: {', '.join(missing)}.",
            missing_models=missing,
        )
