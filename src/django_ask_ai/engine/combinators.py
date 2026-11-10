"""Combined querysets (union) and row-filtered scopes.

Django cannot filter a queryset after ``union()``: ``.filter()`` on it raises
``NotSupportedError``. A row-filtered scope must wrap every queryset with its
filter, so a combined queryset cannot be answered safely there. Refuse it as a
validation error (clean message, audited) before the row filter is applied,
instead of letting the raw database error escape.
"""

from __future__ import annotations

from django.db.models import QuerySet

from ..context.scopes import ResolvedScope
from ..exceptions import AskValidationError


def refuse_combined_under_row_filter(queryset: QuerySet, scope: ResolvedScope) -> None:
    """Raise AskValidationError for union() (or any combinator) under a row filter."""
    if scope.row_filter is None or not queryset.query.combinator:
        return
    raise AskValidationError(
        "Combining results with union is not available in your scope, because "
        "your access is limited to some rows. Ask for each part separately.",
        matched_pattern="union-row-filter",
    )
