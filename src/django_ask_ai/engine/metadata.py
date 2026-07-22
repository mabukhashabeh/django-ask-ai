"""Deterministic answers from introspected schema / project registries.

These answers are built only from host metadata (fields, choices, help_text,
URLs, migration status) — never from free-form LLM knowledge. The LLM may
only translate the finished text into the question's language.
"""

from __future__ import annotations

from typing import Any


def _light_stem(token: str) -> str:
    import re

    t = token
    if re.search(r"[\u0600-\u06FF]", t):
        for suffix in ("ات", "ون", "ين", "ان", "ة", "ه"):
            if len(t) > len(suffix) + 2 and t.endswith(suffix):
                return t[: -len(suffix)]
        return t
    for suffix in ("ies", "es", "s"):
        if t.endswith(suffix) and len(t) - len(suffix) >= 3:
            return t[: -len(suffix)]
    return t


def _question_stems(question: str) -> set[str]:
    from ..introspect.router import tokenize

    return {_light_stem(t) for t in tokenize(question or "")}


def _field_matches_question(field: dict[str, Any], q_stems: set[str]) -> bool:
    if not q_stems:
        return False
    candidates = [field.get("name") or "", field.get("verbose_name") or ""]
    for choice in field.get("choices") or []:
        candidates.append(str(choice.get("value", "")))
        candidates.append(str(choice.get("label", "")))
    from ..introspect.router import tokenize

    for cand in candidates:
        for tok in tokenize(str(cand)):
            if _light_stem(tok) in q_stems:
                return True
    return False


def _render_choices_focus(field: dict[str, Any]) -> str:
    """Short answer listing allowed values for one choices field."""
    name = field.get("verbose_name") or field.get("name") or "field"
    lines = [f"Allowed values for {name} ({field.get('name')}):"]
    for choice in field.get("choices") or []:
        value = choice.get("value")
        label = choice.get("label") or value
        if label and str(label) != str(value):
            lines.append(f"- {value}: {label}")
        else:
            lines.append(f"- {value}")
    return "\n".join(lines)


def render_schema_facts(payload: dict[str, Any], question: str = "") -> str:
    """Structured summary of a schema_lookup payload.

    If ``question`` clearly targets a choices field (e.g. statuses), answer
    with that field's options only — not the full 19-field dump.
    """
    fields = payload.get("fields") or []
    q_stems = _question_stems(question)
    if q_stems:
        focused = [f for f in fields if f.get("choices") and _field_matches_question(f, q_stems)]
        if focused:
            # Prefer common lifecycle field names when several match, else first.
            preferred = {"status", "state", "phase", "kind"}
            focused.sort(
                key=lambda f: (0 if f.get("name") in preferred else 1, f.get("name") or "")
            )
            return _render_choices_focus(focused[0])

    lines = [f"Model: {payload.get('model', '')}"]
    verbose = payload.get("verbose_name") or ""
    if verbose:
        lines.append(f"Label: {verbose}")
    about = (payload.get("about") or "").strip()
    if about:
        lines.append(f"About: {about}")
    if fields:
        lines.append(f"Fields ({len(fields)}):")
        for f in fields:
            bit = f"- {f.get('name')} ({f.get('type')})"
            if f.get("verbose_name"):
                bit += f" [{f['verbose_name']}]"
            if f.get("related_model"):
                bit += f" -> {f['related_model']}"
            if f.get("help"):
                bit += f" — {f['help']}"
            choices = f.get("choices") or []
            if choices:
                rendered = ", ".join(
                    f"{c.get('value')}={c.get('label')}" if c.get("label") else str(c.get("value"))
                    for c in choices[:30]
                )
                bit += f" choices: {rendered}"
            lines.append(bit)
    return "\n".join(lines)


def render_url_facts(payload: list[dict[str, str]]) -> str:
    if not payload:
        return "No matching project URLs found."
    lines = [f"Matching URLs ({len(payload)}):"]
    for row in payload[:40]:
        lines.append(
            f"- {row.get('pattern', '')} name={row.get('name', '')} view={row.get('view', '')}"
        )
    return "\n".join(lines)


def render_migration_facts(payload: Any) -> str:
    if isinstance(payload, dict):
        pending = payload.get("pending") or payload.get("unapplied") or []
        applied = payload.get("applied")
        if pending:
            lines = [f"Pending migrations ({len(pending)}):"]
            for item in pending[:50]:
                lines.append(f"- {item}")
            return "\n".join(lines)
        if applied is False:
            return "Migrations are not fully applied."
        return "All migrations are applied."
    return str(payload)


def is_metadata_payload(output_type: str, payload: Any) -> bool:
    return output_type in {"schema_lookup", "url_lookup", "migration_check"} and payload is not None


def render_metadata_answer(output_type: str, payload: Any, question: str = "") -> str:
    if output_type == "schema_lookup" and isinstance(payload, dict):
        return render_schema_facts(payload, question=question)
    if output_type == "url_lookup" and isinstance(payload, list):
        return render_url_facts(payload)
    if output_type == "migration_check":
        return render_migration_facts(payload)
    return str(payload)
