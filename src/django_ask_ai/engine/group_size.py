"""Minimum group size for aggregate-only fields.

An aggregate-only field (scope key ``aggregate_only``) may be read only as a
Count/Sum/Avg/StdDev/Variance inside ``.aggregate()``. The validator enforces
*where* the field appears, but an aggregate over one row is that row's value:
``Employee.objects.filter(name="Alice").aggregate(s=Sum("salary"))`` returns
Alice's salary.

This module adds the missing rule: before a terminal ``.aggregate()`` that
touches an aggregate-only field runs, count how many non-null values each such
aggregate would combine (honouring the aggregate's own ``filter=`` and
``distinct=``). If any group has fewer values than the scope's
``min_group_size``, the question is refused. An empty group is allowed: its
aggregate is ``None`` and reveals no value.

The count runs on the same row-filtered queryset, so it can only see rows the
asker may see. Aggregate-only fields inside any *other* ``.aggregate()`` (for
example one nested in a filter value) would run before this check, so they are
refused outright.
"""

from __future__ import annotations

import ast
from collections.abc import Iterable, Iterator
from typing import Any

from django.db.models import Aggregate, Count, F, QuerySet

from ..context.scopes import ResolvedScope
from ..exceptions import AskValidationError
from .guardrails import statement_timeout


def _touches(path: str, fields: frozenset[str]) -> bool:
    return bool(set(path.split("__")) & fields)


def refuse_nested_policy_aggregates(
    tree: ast.Expression, terminal_call: ast.Call | None, scope: ResolvedScope
) -> None:
    """Refuse aggregate-only fields in any .aggregate() other than the terminal one.

    Fails closed: any string constant inside such a call that names an
    aggregate-only field counts as a reference.
    """
    fields = frozenset(scope.aggregate_only_field_names())
    if not fields or scope.min_group_size <= 1:
        return
    for node in ast.walk(tree.body):
        if (
            node is terminal_call
            or not isinstance(node, ast.Call)
            or not isinstance(node.func, ast.Attribute)
            or node.func.attr != "aggregate"
        ):
            continue
        for child in ast.walk(node):
            if (
                isinstance(child, ast.Constant)
                and isinstance(child.value, str)
                and _touches(child.value, fields)
            ):
                raise AskValidationError(
                    "Aggregate-only fields can be aggregated only in the final "
                    ".aggregate() of a question, where the minimum group size "
                    "is checked.",
                    matched_pattern="min-group-size",
                )


def _iter_aggregates(expr: Any) -> Iterator[Aggregate]:
    if isinstance(expr, Aggregate):
        yield expr
        return
    get_sources = getattr(expr, "get_source_expressions", None)
    if get_sources is None:
        return
    for source in get_sources():
        if source is not None:
            yield from _iter_aggregates(source)


def _field_names(expr: Any) -> Iterator[str]:
    if isinstance(expr, F):
        yield expr.name
        return
    get_sources = getattr(expr, "get_source_expressions", None)
    if get_sources is None:
        return
    for source in get_sources():
        if source is not None:
            yield from _field_names(source)


def _policy_aggregates(values: Iterable[Any], fields: frozenset[str]) -> list[Aggregate]:
    found = []
    for value in values:
        for agg in _iter_aggregates(value):
            # the aggregated expression only, not its filter=Q(...)
            names = [n for src in agg.source_expressions for n in _field_names(src)]
            if any(_touches(name, fields) for name in names):
                found.append(agg)
    return found


def _condition(agg_filter: Any) -> Any:
    """The Q behind an aggregate's filter (newer Django wraps it in AggregateFilter)."""
    return getattr(agg_filter, "condition", agg_filter)


def enforce_min_group_size(
    queryset: QuerySet, args: list[Any], kwargs: dict[str, Any], scope: ResolvedScope
) -> None:
    """Raise AskValidationError if a policy aggregate combines too few values."""
    fields = frozenset(scope.aggregate_only_field_names())
    minimum = scope.min_group_size
    if not fields or minimum <= 1:
        return
    aggregates = _policy_aggregates([*args, *kwargs.values()], fields)
    if not aggregates:
        return
    counts = {
        f"_ask_group_{i}": Count(
            agg.source_expressions[0],
            filter=_condition(agg.filter),
            distinct=bool(getattr(agg, "distinct", False)),
        )
        for i, agg in enumerate(aggregates)
    }
    with statement_timeout():
        sizes = queryset.aggregate(**counts)
    if any(0 < (size or 0) < minimum for size in sizes.values()):
        raise AskValidationError(
            f"This question aggregates a protected field over fewer than {minimum} "
            "values, which could reveal individual values. Ask about a larger group.",
            matched_pattern="min-group-size",
        )
