"""Deterministic assembly of one-record context + optional LLM narration."""

from __future__ import annotations

from typing import Any

# shown when a record cannot be described safely for this user
RECORD_REFUSAL = "I can't describe this record for you."


def assemble_record_facts(
    instance: Any,
    *,
    excluded_fields: set[str] | None = None,
    max_relations: int = 6,
) -> dict[str, Any]:
    """Build a PII-safe fact dict for one model instance (no LLM)."""
    excluded = set(excluded_fields or ())
    from ..introspect.schema import get_excluded_fields

    excluded |= get_excluded_fields(type(instance))

    fields: dict[str, Any] = {}
    for f in instance._meta.concrete_fields:
        if f.name in excluded or f.name.endswith("_ptr"):
            continue
        value = getattr(instance, f.name, None)
        if hasattr(value, "pk"):
            fields[f.name] = {"pk": value.pk, "str": str(value)[:120]}
        else:
            fields[f.name] = value

    relations: dict[str, int] = {}
    for rel in instance._meta.related_objects:
        accessor = rel.get_accessor_name()
        if not accessor or accessor in excluded:
            continue
        try:
            manager = getattr(instance, accessor)
            relations[accessor] = int(manager.count())
        except Exception:  # noqa: BLE001 - reverse may be broken
            continue
        if len(relations) >= max_relations:
            break

    return {
        "model": instance._meta.label,
        "pk": instance.pk,
        "label": str(instance)[:200],
        "fields": fields,
        "related_counts": relations,
    }


def _facts_to_prose(facts: dict[str, Any]) -> str:
    """Deterministic, readable summary when the format model is down."""
    lines = [
        f"{facts.get('label') or facts.get('model')} (id={facts.get('pk')})",
    ]
    fields = facts.get("fields") or {}
    for key, value in list(fields.items())[:16]:
        if isinstance(value, dict) and "str" in value:
            shown = value["str"]
        else:
            shown = value
        lines.append(f"- {key}: {shown}")
    related = facts.get("related_counts") or {}
    if related:
        lines.append("Related:")
        for key, count in related.items():
            lines.append(f"- {key}: {count}")
    return "\n".join(lines)


def explain_record(
    instance: Any,
    *,
    user: Any = None,
    question: str = "",
) -> str:
    """Narrate one record for a non-technical user.

    Facts are assembled deterministically; one short LLM format call turns
    them into prose in the question's language (defaults to English).
    Always falls back to a structured fact list — never an empty panel.
    """
    from ..context.scopes import resolve_scope_for_user
    from ..exceptions import AskError
    from .formatter import format_answer
    from .record_visibility import (
        hidden_record_fields,
        record_in_scope,
        record_model_visible,
    )

    # fail closed: without a scope we cannot know what to hide
    try:
        resolved = resolve_scope_for_user(user)
    except AskError:
        return RECORD_REFUSAL
    if not record_model_visible(instance, resolved):
        return RECORD_REFUSAL
    if not record_in_scope(instance, resolved, user):
        return RECORD_REFUSAL
    excluded = hidden_record_fields(instance, resolved)

    facts = assemble_record_facts(instance, excluded_fields=excluded)
    plain = _facts_to_prose(facts)
    q = question or f"Explain this {instance._meta.verbose_name} record in plain language."
    try:
        answer, _tin, _tout = format_answer(q, facts, explanation="record summary")
    except Exception:  # noqa: BLE001
        return plain
    text = (answer or "").strip()
    # Bare JSON / empty / obviously broken → structured facts
    if not text or text.startswith("{") or text.startswith("["):
        return plain
    return text
