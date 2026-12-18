"""Answer receipts: what an answer counted, read from the query that ran.

Text-to-SQL answers rarely fail with an error. They fail by picking one
reading of an ambiguous question ("orders" = paid only? which month?) and
returning a confident number. A receipt shows the reader which reading was
taken: model, filters, time window, grouping, aggregation, ordering, limit,
scope and row count.

The receipt is built from the *validated* expression with :mod:`ast`. It
never uses the LLM's own explanation, so it cannot describe a filter the
query does not contain.
"""

from __future__ import annotations

import ast
from dataclasses import asdict, dataclass, field
from typing import Any

# Lookups whose meaning is "a point or window in time".
_DATE_PARTS = frozenset(
    {
        "date",
        "year",
        "iso_year",
        "month",
        "day",
        "week",
        "week_day",
        "iso_week_day",
        "quarter",
        "hour",
        "minute",
        "time",
        "range",
    }
)
_COMPARISONS = {"gt": ">", "gte": ">=", "lt": "<", "lte": "<="}
# Names that make a filter value time-relative ("now", "30 days ago").
_TIME_NAMES = frozenset({"timezone", "timedelta", "datetime", "date", "time", "Now"})

_TERMINAL_AGGREGATES = frozenset(
    {"count", "exists", "first", "last", "earliest", "latest", "get", "in_bulk"}
)


@dataclass(frozen=True)
class AnswerReceipt:
    """Plain facts about the query behind one answer."""

    model: str
    filters: tuple[str, ...] = ()
    period: tuple[str, ...] = ()  # the subset of ``filters`` about time
    grouping: tuple[str, ...] = ()
    fields: tuple[str, ...] = ()
    aggregation: tuple[str, ...] = ()
    ordering: tuple[str, ...] = ()
    modifiers: tuple[str, ...] = ()  # distinct, ...
    limit: str | None = None
    scope: str = ""
    row_filter: bool = False  # the scope narrowed rows to what the user may see
    row_count: int | None = None  # rows returned or matched; None for a single value
    source: str = "generated"  # generated | certified | metric | ...
    assumptions: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        for key, value in data.items():
            if isinstance(value, tuple):
                data[key] = list(value)
        return data


def _mentions_time(node: ast.AST) -> bool:
    """True when ``node`` calls a clock/date name or filters on a date part.

    Only real names and keyword lookups count; a string such as ``"candidate"``
    does not.
    """
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name) and (sub.id in _TIME_NAMES or sub.id.startswith("Trunc")):
            return True
        if isinstance(sub, ast.keyword) and sub.arg:
            parts = sub.arg.split("__")
            if len(parts) > 1 and (parts[-1] in _DATE_PARTS or parts[-2] in _DATE_PARTS):
                return True
    return False


def _describe_kwarg(key: str, value: ast.expr) -> tuple[str, bool]:
    """Return ("created_at >= <value>", is_time) for one filter keyword."""
    parts = key.split("__")
    value_src = ast.unparse(value)
    is_time = _mentions_time(value)
    last = parts[-1]
    if len(parts) > 1 and last in _COMPARISONS:
        path = "__".join(parts[:-1])
        # a date part before the comparison (created_at__year__gte) is time too
        if len(parts) > 2 and parts[-2] in _DATE_PARTS:
            is_time = True
        return f"{path} {_COMPARISONS[last]} {value_src}", is_time
    if len(parts) > 1 and last in _DATE_PARTS:
        path = "__".join(parts[:-1])
        return f"{path} {last} = {value_src}", True
    if len(parts) > 1 and last in {
        "in",
        "isnull",
        "contains",
        "icontains",
        "startswith",
        "istartswith",
        "endswith",
        "iendswith",
        "exact",
        "iexact",
    }:
        path = "__".join(parts[:-1])
        return f"{path} {last} {value_src}", is_time
    return f"{key} = {value_src}", is_time


def _string_args(call: ast.Call) -> tuple[str, ...]:
    out = []
    for arg in call.args:
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            out.append(arg.value)
        else:
            out.append(ast.unparse(arg))
    return tuple(out)


def _chain(node: ast.expr) -> tuple[str | None, list[ast.AST]]:
    """Unwind ``Model.objects.a().b()[:n]`` into (Model, [steps root→leaf])."""
    steps: list[ast.AST] = []
    current: ast.AST = node
    while True:
        if isinstance(current, ast.Subscript):
            steps.append(current)
            current = current.value
        elif isinstance(current, ast.Call) and isinstance(current.func, ast.Attribute):
            steps.append(current)
            current = current.func.value
        elif isinstance(current, ast.Attribute):
            if current.attr == "objects" and isinstance(current.value, ast.Name):
                steps.reverse()
                return current.value.id, steps
            current = current.value
        else:
            return None, []


def _describe_limit(sub: ast.Subscript) -> str:
    sl = sub.slice
    if isinstance(sl, ast.Slice):
        if sl.lower is None and sl.upper is not None:
            return f"first {ast.unparse(sl.upper)}"
        return f"rows [{ast.unparse(sl)}]"
    return f"row {ast.unparse(sl)}"


def build_receipt(
    expression: str,
    *,
    scope: str = "",
    row_filter: bool = False,
    row_count: int | None = None,
    source: str = "generated",
    assumptions: tuple[str, ...] | list[str] = (),
) -> AnswerReceipt | None:
    """Describe ``expression``; ``None`` when it is not a ``Model.objects`` chain."""
    if not expression:
        return None
    try:
        tree = ast.parse(expression.strip(), mode="eval")
    except SyntaxError:
        return None
    model, steps = _chain(tree.body)
    if model is None:
        return None

    filters: list[str] = []
    period: list[str] = []
    grouping: list[str] = []
    fields: list[str] = []
    aggregation: list[str] = []
    ordering: list[str] = []
    modifiers: list[str] = []
    limit: str | None = None
    pending_values: tuple[str, ...] = ()

    for step in steps:
        if isinstance(step, ast.Subscript):
            limit = _describe_limit(step)
            continue
        assert isinstance(step, ast.Call) and isinstance(step.func, ast.Attribute)
        name = step.func.attr
        if name in {"filter", "exclude", "get"}:
            prefix = "NOT " if name == "exclude" else ""
            for arg in step.args:
                text = ast.unparse(arg)
                filters.append(prefix + text)
                if _mentions_time(arg):
                    period.append(prefix + text)
            for kw in step.keywords:
                if kw.arg is None:
                    continue
                text, is_time = _describe_kwarg(kw.arg, kw.value)
                filters.append(prefix + text)
                if is_time:
                    period.append(prefix + text)
            if name == "get":
                aggregation.append("get()")
        elif name in {"values", "values_list", "only"}:
            pending_values = _string_args(step)
            fields.extend(pending_values)
        elif name in {"annotate", "aggregate"}:
            if name == "annotate" and pending_values:
                grouping.extend(pending_values)
                for value in pending_values:
                    if value in fields:
                        fields.remove(value)
                pending_values = ()
            aggregation.extend(ast.unparse(arg) for arg in step.args)
            aggregation.extend(
                f"{kw.arg} = {ast.unparse(kw.value)}" for kw in step.keywords if kw.arg
            )
        elif name == "order_by":
            ordering.extend(_string_args(step))
        elif name == "distinct":
            modifiers.append("distinct")
        elif name in _TERMINAL_AGGREGATES and name != "get":
            aggregation.append(f"{name}()")

    return AnswerReceipt(
        model=model,
        filters=tuple(filters),
        period=tuple(period),
        grouping=tuple(grouping),
        fields=tuple(fields),
        aggregation=tuple(aggregation),
        ordering=tuple(ordering),
        modifiers=tuple(modifiers),
        limit=limit,
        scope=scope,
        row_filter=row_filter,
        row_count=row_count,
        source=source or "generated",
        assumptions=tuple(assumptions),
    )
