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
  related object's ``str()``, a value the same user is refused via ``ask()``.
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
