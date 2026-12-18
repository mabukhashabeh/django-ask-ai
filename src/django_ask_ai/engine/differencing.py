"""Differencing guard for aggregate-only fields.

The minimum group size (engine/group_size.py) looks at one query. Two
queries can still isolate one row: the sum over a team and the sum over the
same team without Alice are both large groups, and their difference is
Alice's value. This is the classic *differencing* (tracker) attack on
statistical databases.

With a scope's ``differencing_window`` (seconds, 0 = off) the guard keeps,
for every policy aggregate it releases, the primary keys of the rows that
aggregate combined, on that answer's ``AskLog`` row. Before a new policy
aggregate runs, its rows are compared with the user's earlier released
groups for the same scope, model and field inside the window. If the two
sets differ by at least one but fewer than ``min_group_size`` rows, the
question is refused: the difference of the two answers would describe that
small set of rows.

What it does not cover, by design (see docs/scopes.md): combinations of
three or more answers, several users pooling their answers, and two
requests that run at the same moment. It needs ``AUDIT_REQUIRED`` so an
answer is never released without the history the next check reads.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.db.models import QuerySet
from django.utils import timezone

from ..context.scopes import ResolvedScope
from ..exceptions import AskValidationError
from .group_size import _condition, _field_names, _policy_aggregates, _touches
from .guardrails import statement_timeout

# how many earlier answers are compared; older ones in the window are ignored
HISTORY_LIMIT = 200


def guard_enabled(scope: ResolvedScope, user: Any) -> bool:
    return (
        scope.differencing_window > 0
        and scope.min_group_size > 1
        and bool(scope.aggregate_only_field_names())
        and getattr(user, "pk", None) is not None
    )


def policy_groups(
    queryset: QuerySet, args: list[Any], kwargs: dict[str, Any], scope: ResolvedScope
) -> list[dict[str, Any]]:
    """The rows each policy aggregate in the call would combine, as sorted pk strings."""
    fields = frozenset(scope.aggregate_only_field_names())
    groups = []
    for agg in _policy_aggregates([*args, *kwargs.values()], fields):
        source = agg.source_expressions[0]
        rows = queryset.alias(_ask_src=source).filter(_ask_src__isnull=False)
        condition = _condition(agg.filter)
        if condition is not None:
            rows = rows.filter(condition)
        with statement_timeout():
            keys = sorted({str(pk) for pk in rows.values_list("pk", flat=True)})
        names = sorted(
            {
                part
                for name in _field_names(source)
                if _touches(name, fields)
                for part in name.split("__")
                if part in fields
            }
        )
        groups.append(
            {"model": queryset.model._meta.label_lower, "field": ",".join(names), "keys": keys}
        )
    return groups


def refuse_differencing(groups: list[dict[str, Any]], user: Any, scope: ResolvedScope) -> None:
    """Raise AskValidationError if a group nearly repeats one already released."""
    if not groups:
        return
    from ..models import AskLog

    since = timezone.now() - timedelta(seconds=scope.differencing_window)
    earlier = (
        AskLog.objects.filter(
            user_id=user.pk,
            scope=scope.name,
            blocked=False,
            created_at__gte=since,
            aggregate_groups__isnull=False,
        )
        .order_by("-created_at")
        .values_list("aggregate_groups", flat=True)[:HISTORY_LIMIT]
    )
    minimum = scope.min_group_size
    for stored in earlier:
        for old in stored or []:
            for new in groups:
                if old.get("model") != new["model"] or old.get("field") != new["field"]:
                    continue
                differ = len(set(old.get("keys") or []) ^ set(new["keys"]))
                if 0 < differ < minimum:
                    raise AskValidationError(
                        "This question's group differs from an earlier answer's by "
                        f"fewer than {minimum} records, so comparing the two could "
                        "reveal individual values. Ask about a clearly different group.",
                        matched_pattern="differencing",
                    )
