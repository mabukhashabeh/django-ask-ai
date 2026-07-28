"""Deterministic definition / breakdown answers — no LLM required."""

from __future__ import annotations

import re

from ..introspect.router import tokenize
from ..introspect.schema import ModelInfo, build_model_info

_DEFINITION_RE = re.compile(
    r"(?i)^\s*("
    r"what\s+is\s+(a|an|the)\s+"
    r"|what's\s+(a|an|the)\s+"
    r"|what\s+is\s+[\"'\w\u0600-\u06FF]"  # what is X (not what's wrong)
    r"|define\s+"
    r"|ما\s*هو\b|ما\s*هي\b|ما\s*معنى\b|عرف\b"
    r")"
)

_BREAKDOWN_RE = re.compile(
    r"(?i)(?:"
    r"\b(?:how\s+many|count|number\s+of|كم|عدد)\b.+\b(?:per|by|لكل|حسب)\b"
    r"|\b(?:orders?|invoices?|items?|records?|rows?)\b.+\bby\b\s+\w+"
    r"|\bby\s+(?:status|state|type|category|priority)\b"
    r")"
)


def is_definition_question(question: str) -> bool:
    q = (question or "").strip()
    if not q:
        return False
    # choice/schema questions are handled elsewhere
    if structure_question(q):
        return False
    if _DEFINITION_RE.search(q):
        return True
    low = q.lower()
    return ("يعني" in low or "معنى" in low) and "values" not in low


def is_breakdown_question(question: str) -> bool:
    return bool(_BREAKDOWN_RE.search(question or ""))


def _term_from_definition_question(question: str) -> str | None:
    """Extract ``X`` from ``what is X?`` / ``ما هو X`` style asks."""
    q = (question or "").strip()
    m = re.match(
        (
            r"(?i)^\s*(?:what(?:'s|\s+is)\s+(?:a|an|the)?\s*|define\s+"
            r"|ما\s*هو\s*|ما\s*هي\s*|ما\s*معنى\s*)(.+?)\s*\??\s*$"
        ),
        q,
    )
    if not m:
        return None
    term = m.group(1).strip().strip("\"'")
    return term or None


def answer_definition(
    question: str,
    *,
    model: type | None = None,
) -> str | None:
    """Plain-language definition from host metadata only (never invent)."""
    from ..context.business import get_glossary, get_rules
    from .language import dominant_script

    glossary = get_glossary()
    q_lower = (question or "").lower()
    q_tokens = set(tokenize(question or ""))
    asked = _term_from_definition_question(question) if is_definition_question(question) else None

    # Short "what is X?" — only answer when X matches glossary / model noun / a
    # rule that actually mentions X. Do NOT dump ask_business for every anchored
    # model (that made "what is ppl?" return Loan prose).
    if asked and len(asked.split()) <= 2 and len(asked) <= 24:
        asked_l = asked.lower().strip()
        parts: list[str] = []
        for term, target in glossary.items():
            t = term.lower()
            if t == asked_l or t in asked_l or asked_l in t:
                parts.append(f"{term} → {target}")
        if model is not None:
            info = build_model_info(model)
            nouns = {
                info.model_name.lower(),
                (info.verbose_name or "").lower(),
                f"{info.model_name.lower()}s",
            }
            nouns.update(tokenize(info.verbose_name or ""))
            nouns.update(tokenize(info.model_name))
            if asked_l in nouns:
                note = (info.business_note or "").strip() or (info.docstring or "").strip()
                if note:
                    noun = info.verbose_name or info.model_name
                    parts.append(f"{noun}: {note}")
        for rule in get_rules():
            if asked_l in rule.lower():
                parts.append(rule)
        if parts:
            return _dedupe_join(parts)
        known = sorted(glossary.keys(), key=str.lower)[:12]
        script = dominant_script(question) or "latin"
        if script == "arabic":
            listing = "، ".join(known) if known else "لا توجد مصطلحات في المسرد"
            return f"لا يوجد تعريف لـ «{asked}» في سياق المشروع. " f"المصطلحات المعروفة: {listing}."
        listing = ", ".join(known) if known else "none configured"
        return f"“{asked}” is not in this project’s glossary. " f"Known terms: {listing}."

    parts = []
    if model is not None:
        info = build_model_info(model)
        note = (info.business_note or "").strip() or (info.docstring or "").strip()
        if note:
            noun = info.verbose_name or info.model_name
            parts.append(f"{noun}: {note}")

    for rule in get_rules():
        rule_tokens = set(tokenize(rule))
        if rule_tokens & q_tokens or any(
            t in rule.lower() for t in re.findall(r"[a-z\u0600-\u06FF]{4,}", q_lower)
        ):
            parts.append(rule)

    for term, target in glossary.items():
        if term.lower() in q_lower:
            parts.append(f"{term} → {target}")

    if parts:
        return _dedupe_join(parts)
    return None


def _dedupe_join(parts: list[str]) -> str:
    seen: set[str] = set()
    out: list[str] = []
    for part in parts:
        if part not in seen:
            seen.add(part)
            out.append(part)
    return "\n".join(out)


def breakdown_expression(question: str, model: type) -> str | None:
    """Build ``Model.objects.values(field).annotate(n=Count('pk'))`` for choice fields."""
    info = build_model_info(model)
    field = _choices_field_from_question(question, info)
    if field is None:
        return None
    name = model.__name__
    pk = model._meta.pk.name
    return f'{name}.objects.values("{field}").annotate(n=Count("{pk}")).order_by("-n")'


def _choices_field_from_question(question: str, info: ModelInfo) -> str | None:
    q_lower = (question or "").lower()
    q_tokens = set(tokenize(question or ""))
    best: tuple[int, str] | None = None
    for f in info.fields:
        if not f.choices:
            continue
        candidates = [f.name, f.verbose_name or ""]
        score = 0
        for cand in candidates:
            c = (cand or "").strip().lower()
            if not c:
                continue
            if c in q_lower:
                score = max(score, 100 + len(c))
            overlap = len(set(tokenize(c)) & q_tokens)
            if overlap:
                score = max(score, 10 * overlap)
        if score and (best is None or score > best[0]):
            best = (score, f.name)
    return best[1] if best else None


def structure_question(question: str) -> bool:
    """True when the user is asking about schema/choices, not business meaning."""
    low = (question or "").lower()
    markers = (
        "possible values",
        "what values",
        "which values",
        "what do the",
        "values mean",
        "choices",
        "statuses",
        "fields",
        "schema",
        "column",
        "relation",
        "relations",
        "relationship",
        "relationships",
        "related to",
        "foreign key",
        "foreign keys",
        "how do models",
        "looks like",  # "what do the relations look like"
        "structure of",
        "project structure",
        "relation type",
        "relationship type",
        "many-to-one",
        "many to one",
        "one-to-many",
        "one to many",
        "many-to-many",
        "one-to-one",
        "قيم",
        "الحالات",
        "العلاقات",
    )
    if any(m in low for m in markers):
        return True
    # "what's the … between Customer and Order?" (FK / join questions)
    if re.search(r"\bbetween\b.+\band\b", low) and re.search(
        r"\b(type|link|join|connect|related|fk)\b", low
    ):
        return True
    return False


def relations_overview(infos: list[ModelInfo], *, max_models: int = 40) -> str:
    """Deterministic ER-style summary of FK relations across visible models."""
    # Prefer host apps; fall back to everything if the scope is contrib-only.
    host = [i for i in infos if i.app_label not in {"admin", "auth", "contenttypes", "sessions"}]
    pool = host or list(infos)
    lines = ["Model relations (foreign keys):"]
    shown = 0
    for info in pool[:max_models]:
        fks = [f for f in info.fields if f.is_relation and f.related_model]
        if not fks:
            continue
        shown += 1
        bits = [f"{f.name} → {f.related_model}" for f in fks]
        lines.append(f"- {info.label}: " + "; ".join(bits))
    if shown == 0:
        return "No foreign-key relations are visible in your current scope."
    return "\n".join(lines)


def relation_between(question: str, infos: list[ModelInfo]) -> str | None:
    """If the ask names two models, describe the FK link between them."""
    named: list[ModelInfo] = []
    low = (question or "").lower()
    for info in infos:
        noun = (info.verbose_name or "").lower()
        candidates = {
            info.model_name.lower(),
            noun,
            f"{noun}s" if noun and not noun.endswith("s") else noun,
            info.label.split(".")[-1].lower(),
        }
        if any(c and c in low for c in candidates if len(c) >= 3):
            named.append(info)
    # unique by label, keep order
    seen: set[str] = set()
    uniq: list[ModelInfo] = []
    for info in named:
        if info.label not in seen:
            seen.add(info.label)
            uniq.append(info)
    if len(uniq) < 2:
        return None
    a, b = uniq[0], uniq[1]
    links: list[str] = []
    for src, dst in ((a, b), (b, a)):
        for f in src.fields:
            if not f.is_relation or not f.related_model:
                continue
            if f.related_model.lower() in {
                dst.label.lower(),
                dst.model_name.lower(),
            }:
                # Django FK: many Order → one Customer
                links.append(
                    f"{src.label}.{f.name} → {f.related_model} "
                    f"(many-to-one from {src.model_name} to {dst.model_name})"
                )
    if not links:
        return (
            f"No direct foreign key between {a.label} and {b.label} "
            f"is visible in your current scope."
        )
    return "Relation type:\n- " + "\n- ".join(links)
