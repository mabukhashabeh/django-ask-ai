"""Deterministic today/yesterday answers — zero LLM tokens.

Production rule: day-scoped questions must never return an unfiltered count.
When the LLM forgets the date filter, we either rebuild from schema or inject
one onto a known date/datetime field.
"""

from __future__ import annotations

import re

from ..introspect.schema import ModelInfo, build_model_info

_DAY_TODAY = frozenset({"today", "اليوم", "hoy", "heute", "aujourd"})
_DAY_YESTERDAY = frozenset({"yesterday", "أمس", "امس", "البارحة", "ayer", "hier", "gestern"})

# Prefer event/business timestamps over audit columns. "appointments today"
# should use scheduled_at, not created_at, when both exist.
_EVENT_DATE_FIELDS = (
    "scheduled_at",
    "scheduled",
    "starts_at",
    "start_at",
    "start",
    "placed_at",
    "borrowed_at",
    "due_at",
    "occurs_at",
    "event_at",
    "appointment_at",
    "booked_at",
    "occurred_at",
)
_AUDIT_DATE_FIELDS = (
    "created_at",
    "created",
    "date_joined",
    "timestamp",
    "updated_at",
    "modified_at",
)
_EVENT_NAME_HINTS = ("sched", "start", "plac", "due", "borrow", "book", "occur", "event")
_AUDIT_NAME_HINTS = ("creat", "join", "modif", "updat")


def temporal_day(question: str) -> str | None:
    """Return ``today`` / ``yesterday`` if the question names a calendar day."""
    from ..introspect.router import _within_one_edit

    words = re.findall(r"[\w]+", (question or "").lower(), re.UNICODE)
    for w in words:
        if w in _DAY_TODAY or any(_within_one_edit(w, t) for t in ("today",) if len(w) >= 4):
            return "today"
        if w in _DAY_YESTERDAY or any(
            _within_one_edit(w, t) for t in ("yesterday",) if len(w) >= 4
        ):
            return "yesterday"
    return None


def is_temporal_count_question(question: str) -> bool:
    """True for count/how-many style asks scoped to today/yesterday."""
    if temporal_day(question) is None:
        return False
    from .intent import looks_quantitative

    return looks_quantitative(question) or bool(
        re.search(r"(?i)\b(records?|rows?|items?|entries?|\w{3,}s)\b", question or "")
    )


def pick_date_field(model: type) -> str | None:
    """Best date/datetime field for day filters on this model."""
    info = build_model_info(model)
    return pick_date_field_from_info(info)


def pick_date_field_from_info(info: ModelInfo) -> str | None:
    dated = [
        f
        for f in info.fields
        if f.internal_type in {"DateField", "DateTimeField"} and not f.is_relation
    ]
    if not dated:
        return None
    by_name = {f.name: f for f in dated}
    for preferred in _EVENT_DATE_FIELDS:
        if preferred in by_name:
            return preferred
    for f in dated:
        lname = f.name.lower()
        if any(h in lname for h in _EVENT_NAME_HINTS):
            return f.name
    for preferred in _AUDIT_DATE_FIELDS:
        if preferred in by_name:
            return preferred
    for f in dated:
        lname = f.name.lower()
        if any(h in lname for h in _AUDIT_NAME_HINTS):
            return f.name
    return dated[0].name


def temporal_count_expression(model: type, question: str) -> str | None:
    """Build ``Model.objects.filter(<date>__date=...).count()`` for the ask."""
    day = temporal_day(question)
    field = pick_date_field(model)
    if not day or not field:
        return None
    name = model.__name__
    day_expr = (
        "timezone.localdate()" if day == "today" else "(timezone.localdate() - timedelta(days=1))"
    )
    # optional status word in the question
    status = _status_from_question(question, model)
    parts = [f"{field}__date={day_expr}"]
    if status:
        parts.insert(0, f'status="{status}"')
    return f"{name}.objects.filter({', '.join(parts)}).count()"


def inject_temporal_filter(expr: str, model: type | None, question: str) -> str | None:
    """Rewrite a bare queryset expr to include the missing day filter."""
    if model is None:
        return None
    day = temporal_day(question)
    field = pick_date_field(model)
    if not day or not field:
        return None
    day_expr = (
        "timezone.localdate()" if day == "today" else "(timezone.localdate() - timedelta(days=1))"
    )
    clause = f"{field}__date={day_expr}"
    if clause.replace(" ", "") in expr.replace(" ", ""):
        return expr
    name = model.__name__
    # Model.objects.count() → Model.objects.filter(...).count()
    bare = re.match(rf"^{re.escape(name)}\.objects\.count\(\)\s*$", expr.strip())
    if bare:
        return f"{name}.objects.filter({clause}).count()"
    # Model.objects.filter(...).count() → add kwarg
    m = re.match(
        rf"^({re.escape(name)}\.objects\.filter\()(.*)(\)\.count\(\)\s*)$",
        expr.strip(),
        flags=re.DOTALL,
    )
    if m:
        inner = m.group(2).strip()
        merged = f"{inner}, {clause}" if inner else clause
        return f"{m.group(1)}{merged}{m.group(3)}"
    # Model.objects.all().count()
    m2 = re.match(rf"^{re.escape(name)}\.objects\.all\(\)\.count\(\)\s*$", expr.strip())
    if m2:
        return f"{name}.objects.filter({clause}).count()"
    # Model.objects.filter(status=...).count() already handled; fallback rebuild
    rebuilt = temporal_count_expression(model, question)
    return rebuilt


_PERIOD_RE = re.compile(
    r"(?i)\b(?:per|by|لكل|حسب)\s+(quarter|month|year|ربع|شهر|سنة)\b"
    r"|\b(quarterly|monthly|yearly)\b"
)
_YEAR_RE = re.compile(r"\b(20\d{2})\b")

_PERIOD_MAP = {
    "quarter": "quarter",
    "quarterly": "quarter",
    "ربع": "quarter",
    "month": "month",
    "monthly": "month",
    "شهر": "month",
    "year": "year",
    "yearly": "year",
    "سنة": "year",
}


def period_grain(question: str) -> str | None:
    """Return ``quarter`` / ``month`` / ``year`` when the ask wants a time bucket."""
    m = _PERIOD_RE.search(question or "")
    if not m:
        return None
    raw = (m.group(1) or m.group(2) or "").lower()
    return _PERIOD_MAP.get(raw)


def year_in_question(question: str) -> int | None:
    m = _YEAR_RE.search(question or "")
    return int(m.group(1)) if m else None


def is_period_breakdown_question(question: str) -> bool:
    """True for count asks broken down by quarter/month (optionally for a year)."""
    if period_grain(question) is None:
        return False
    from .intent import looks_quantitative

    return looks_quantitative(question) or bool(
        re.search(r"(?i)\b(records?|rows?|items?|entries?|\w{3,}s)\b", question or "")
    )


def period_breakdown_expression(model: type, question: str) -> str | None:
    """Build a Trunc/Extract group-by for year-scoped period asks — zero LLM."""
    grain = period_grain(question)
    field = pick_date_field(model)
    if not grain or not field:
        return None
    name = model.__name__
    pk = model._meta.pk.name
    year = year_in_question(question)
    filt = f"{field}__year={year}" if year is not None else ""
    base = f"{name}.objects"
    if filt:
        base = f"{base}.filter({filt})"
    if grain == "quarter":
        return (
            f'{base}.annotate(period=ExtractQuarter("{field}"))'
            f'.values("period").annotate(n=Count("{pk}")).order_by("period")'
        )
    if grain == "month":
        return (
            f'{base}.annotate(period=ExtractMonth("{field}"))'
            f'.values("period").annotate(n=Count("{pk}")).order_by("period")'
        )
    # year buckets
    return (
        f'{base}.annotate(period=ExtractYear("{field}"))'
        f'.values("period").annotate(n=Count("{pk}")).order_by("period")'
    )


def humanize_period_rows(
    rows: list,
    *,
    grain: str,
    year: int | None = None,
) -> str:
    """Plain English lines for period breakdown payloads."""
    if not rows:
        scope = f" in {year}" if year else ""
        return f"No matching records{scope}."
    label = {"quarter": "Q", "month": "M", "year": ""}.get(grain, "")
    bits: list[str] = []
    for row in rows[:40]:
        if not isinstance(row, dict):
            continue
        period = row.get("period")
        n = row.get("n", 0)
        if period is None:
            continue
        if grain == "year":
            bits.append(f"{period}: {n}")
        else:
            bits.append(f"{label}{period}: {n}")
    if not bits:
        return "No rows."
    head = f"{year} by {grain}" if year else f"By {grain}"
    return f"{head}: " + ", ".join(bits) + "."


def _status_from_question(question: str, model: type) -> str | None:
    """Pick a choices-field value mentioned in the question (any field name)."""
    info = build_model_info(model)
    q = (question or "").lower()
    # Prefer common lifecycle field names, then any choices field.
    preferred = ("status", "state", "phase", "kind")
    fields = [f for f in info.fields if f.choices]
    fields.sort(key=lambda f: (0 if f.name in preferred else 1, f.name))
    for status_field in fields:
        for value, label in status_field.choices:
            v = str(value).lower()
            lab = str(label).lower()
            if re.search(rf"(?<!\w){re.escape(v)}(?!\w)", q) or re.search(
                rf"(?<!\w){re.escape(lab)}(?!\w)", q
            ):
                return str(value)
    return None
