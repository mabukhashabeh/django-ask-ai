"""What one record may show on the record surfaces.

``instance.ask_about()`` renders a single record into the prompt and
``explain_record()`` sends one to the format model. Those surfaces must hide
the same things the query surfaces hide:

- fields excluded by the model (``ask_exclude``) or the PII / sensitive-name
  heuristics;
- fields the scope excludes or allows only in conditions / aggregates;
- relations (forward or reverse) whose target model the scope cannot see,
  because of its schema list, an agent profile, or a missing
  ``view_<model>`` permission. Rendering such a relation would show the
  related object's ``str()``, a value the same user is refused via ``ask()``;
- the record itself when it lies outside the scope's ``row_filter`` or the
  project's object-permission filter (``record_in_scope``).
"""

from __future__ import annotations

from typing import Any

from ..context.scopes import ResolvedScope
from ..introspect.schema import build_tier0_index, get_excluded_fields


def _visible_labels(resolved: ResolvedScope) -> set[str]:
    return {info.label for info in build_tier0_index() if resolved.is_model_visible(info)}


def record_model_visible(instance: Any, resolved: ResolvedScope) -> bool:
    """True when the scope may see the record's own model."""
    return instance._meta.label in _visible_labels(resolved)


def hidden_record_fields(instance: Any, resolved: ResolvedScope) -> set[str]:
    """Field names and reverse accessors to leave out of one rendered record."""
    model = type(instance)
    hidden = get_excluded_fields(model) | resolved.output_hidden_field_names()
    visible = _visible_labels(resolved)
    for f in model._meta.get_fields():
        related = getattr(f, "related_model", None)
        if not getattr(f, "is_relation", False) or related is None:
            continue
        if related._meta.label in visible:
            continue
        if getattr(f, "auto_created", False) and not getattr(f, "concrete", False):
            accessor = f.get_accessor_name()
            if accessor:
                hidden.add(accessor)
        else:
            hidden.add(f.name)
    return hidden


def record_in_scope(instance: Any, resolved: ResolvedScope, user: Any) -> bool:
    """True when the record is one of the rows the user may query.

    The query surfaces wrap every queryset with the scope's ``row_filter``
    and, for models listed under ``ASK_AI["OBJECT_PERMISSIONS"]``, the
    project's object filter. A single record shown on a record surface must
    pass the same two filters, or it would describe a row that ``ask()``
    never returns to this user. Fails closed: an unsaved record, or a row
    filter that cannot be applied to the record's model, is not in scope.
    """
    from django.core.exceptions import FieldError

    from ..conf import ask_settings
    from .object_permissions import apply_object_filter, guarded_models, is_active

    model = type(instance)
    filtered = resolved.row_filter is not None or (is_active(user) and model in guarded_models())
    if not filtered:
        return True
    if instance.pk is None:
        return False
    try:
        queryset = resolved.apply_row_filter(model._default_manager.all(), user)
        queryset = apply_object_filter(queryset, user)
        return bool(queryset.using(ask_settings.DATABASE_ALIAS).filter(pk=instance.pk).exists())
    except FieldError:
        return False
