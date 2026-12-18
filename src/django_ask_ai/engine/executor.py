"""Safe execution of validated queryset expressions.

Terminal methods (``count()``, ``aggregate()``, ``first()``, ...) execute the
query the instant they run. If we simply ``eval`` the whole expression, a
row-filtered scope would be bypassed: ``Order.objects.count()`` would count
every row before the filter is applied. So we peel any trailing terminal call
and slices off the validated AST, evaluate only the lazy queryset core in the
sandbox, wrap it with the scope's row filter and DB alias, gate the cost, then
re-apply the slices and terminal call under a statement timeout.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import Any

from django.core.exceptions import FieldError
from django.db import models

from ..conf import ask_settings
from ..context.scopes import ResolvedScope
from ..exceptions import AskValidationError
from .combinators import refuse_combined_under_row_filter
from .differencing import guard_enabled, policy_groups, refuse_differencing
from .group_size import enforce_min_group_size, refuse_nested_policy_aggregates
from .guardrails import ExecutionResult, execute_queryset, gate_cost, statement_timeout
from .object_permissions import apply_object_filter, is_active, refuse_guarded_joins
from .permissions import check_view_permissions
from .validator import QuerysetValidator

TERMINAL_METHODS = frozenset(
    {"count", "exists", "first", "last", "earliest", "latest", "aggregate"}
)


def _unparse(node: ast.AST, source: str) -> str:
    """ast.unparse with a Python 3.8 fallback via source segments."""
    if hasattr(ast, "unparse"):
        return ast.unparse(node)
    segment = ast.get_source_segment(source, node)
    if segment is None:  # pragma: no cover - single-line normalized input
        raise AskValidationError("Could not extract expression segment.", matched_pattern="segment")
    return segment


def _unwrap_index(sl: ast.AST) -> ast.AST:
    """Python 3.8 wraps subscript values in ast.Index; unwrap for uniformity."""
    if sl.__class__.__name__ == "Index":
        return sl.value  # type: ignore[attr-defined]
    return sl


def normalize_expression(expr: str, allowed_models: dict[str, type]) -> str:
    """Deterministic cleanup of common LLM slips before validation.

    - strips code fences and a trailing semicolon
    - collapses multi-line chained expressions onto one line
    - strips app-label prefixes: shop.Order.objects -> Order.objects
    - rewrites module-style temporal idioms to the frozen-namespace names
      (datetime.date.today() -> date.today(), datetime.timedelta -> timedelta)
    - if the result still fails to parse, repairs common JSON-escaping and
      smart-quote damage (name="test\\" -> name="test") and retries once

    The validator still gates the result; this only removes noise.
    """
    import re

    expr = expr.strip()
    if expr.startswith("```"):
        expr = re.sub(r"^```(?:python)?\s*|\s*```$", "", expr, flags=re.DOTALL).strip()
    expr = expr.rstrip(";")
    # invisible bidi/zero-width marks leak in around RTL text; never valid code
    expr = re.sub(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]", "", expr)
    expr = " ".join(expr.split())
    # ".method" continuation glued after ")" needs no space: harmless either way
    for name in allowed_models:
        expr = re.sub(rf"\b[\w.]+\.({re.escape(name)})\.objects\b", r"\1.objects", expr)
    # the namespace binds date/datetime/timedelta directly (not the module)
    expr = re.sub(r"\bdatetime\.(date|datetime|timedelta|timezone)\b", r"\1", expr)
    expr = re.sub(r"\bdjango\.utils\.timezone\b", "timezone", expr)
    expr = expr.strip()

    # syntax-repair pass: only fires when the expression cannot parse, so a
    # legitimate backslash or curly quote inside a parseable string survives
    try:
        ast.parse(expr, mode="eval")
    except (SyntaxError, ValueError):
        candidate = expr.replace('\\"', '"').replace("\\'", "'")
        candidate = candidate.translate(str.maketrans("\u201c\u201d\u2018\u2019", "\"\"''"))
        try:
            ast.parse(candidate, mode="eval")
        except (SyntaxError, ValueError):
            pass
        else:
            expr = candidate
    return expr


@dataclass
class _Peeled:
    core_source: str
    slices: list[ast.Subscript]
    terminal_call: ast.Call | None
    terminal_attr: str | None


def _peel(tree: ast.Expression, source: str) -> _Peeled:
    node: ast.AST = tree.body
    slices: list[ast.Subscript] = []
    while isinstance(node, ast.Subscript):
        slices.append(node)
        node = node.value
    terminal_attr = None
    terminal_call = None
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in TERMINAL_METHODS
    ):
        terminal_attr = node.func.attr
        terminal_call = node
        node = node.func.value
    return _Peeled(_unparse(node, source), slices, terminal_call, terminal_attr)


class _RowFilteredModel:
    """Stand-in for a model class in the sandbox namespace.

    The validator only allows ``<Model>.objects`` on a model name, so this is
    the whole surface: ``objects`` returns the row-filtered queryset. That
    covers querysets nested in filter/exclude arguments (``pk__in=...``,
    ``customer__in=...``), which compile to subqueries the outer row filter
    never reaches. Models listed under ``ASK_AI["OBJECT_PERMISSIONS"]`` are
    also passed through the project's object-permission filter here.
    """

    def __init__(self, model: type, scope: ResolvedScope, user: Any) -> None:
        self._model = model
        self._scope = scope
        self._user = user

    @property
    def objects(self) -> models.QuerySet:
        try:
            queryset = self._scope.apply_row_filter(self._model._default_manager.all(), self._user)
        except FieldError as exc:
            # fail closed: never fall back to an unfiltered queryset
            raise AskValidationError(
                f"The row filter of your scope cannot be applied to {self._model.__name__}.",
                matched_pattern="nested-queryset",
            ) from exc
        return apply_object_filter(queryset, self._user)


def _row_filtered_models(
    validator: QuerysetValidator, scope: ResolvedScope, user: Any
) -> dict[str, Any] | None:
    """Model names bound to filtered stand-ins, or None when nothing filters rows."""
    if scope.row_filter is None and not is_active(user):
        return None
    return {
        name: _RowFilteredModel(model, scope, user)
        for name, model in validator.allowed_models.items()
    }


def _run_queryset_expression(
    expr: str,
    validator: QuerysetValidator,
    *,
    user: Any,
    scope: ResolvedScope,
    excluded_fields: set[str],
    return_qs: bool = False,
    confirm: bool = False,
) -> tuple[ExecutionResult | None, models.QuerySet | None, str]:
    """Validate, wrap with the row filter, gate cost, then execute.

    Returns ``(result, queryset, expression)``. ``queryset`` is the
    row-filtered lazy queryset (for ``return_qs``); ``result`` is None in that
    case.
    """
    expr = normalize_expression(expr, validator.allowed_models)
    tree = validator.validate(expr)
    check_view_permissions(tree, validator.allowed_models, user)
    refuse_guarded_joins(tree, validator.allowed_models, user)
    peeled = _peel(tree, expr)
    refuse_nested_policy_aggregates(tree, peeled.terminal_call, scope)
    validated = expr

    # every <Model>.objects in the expression (root or nested) is row-filtered
    scoped = _row_filtered_models(validator, scope, user)
    core = validator.execute(peeled.core_source, scoped)
    if isinstance(core, models.Manager):
        core = core.all()
    if not isinstance(core, models.QuerySet):
        raise AskValidationError(
            "Expression core did not produce a queryset.", matched_pattern="core"
        )

    refuse_combined_under_row_filter(core, scope)
    queryset = scope.apply_row_filter(core, user)
    queryset = queryset.using(ask_settings.DATABASE_ALIAS)

    if return_qs and peeled.terminal_call is None and not peeled.slices:
        return None, queryset, validated

    cost = gate_cost(queryset, confirm=confirm)

    for subscript in reversed(peeled.slices):
        sl = _unwrap_index(subscript.slice)
        if isinstance(sl, ast.Slice):
            lower = sl.lower.value if isinstance(sl.lower, ast.Constant) else None
            upper = sl.upper.value if isinstance(sl.upper, ast.Constant) else None
            queryset = queryset[lower:upper]
        elif isinstance(sl, ast.Constant):
            queryset = queryset[sl.value : sl.value + 1]

    if peeled.terminal_call is None:
        if return_qs and isinstance(queryset, models.QuerySet):
            return None, queryset, validated
        result = execute_queryset(queryset, excluded_fields=excluded_fields, confirm=confirm)
        result.estimated_cost = cost if cost is not None else result.estimated_cost
        return result, None, validated

    # terminal scalar: evaluate call args in the sandbox, run under timeout
    call = peeled.terminal_call
    args = [validator.execute_value(_unparse(a, expr), scoped) for a in call.args]
    kwargs = {
        kw.arg: validator.execute_value(_unparse(kw.value, expr), scoped)
        for kw in call.keywords
        if kw.arg is not None
    }
    groups = None
    if peeled.terminal_attr == "aggregate":
        enforce_min_group_size(queryset, args, kwargs, scope)
        if guard_enabled(scope, user):
            groups = policy_groups(queryset, args, kwargs, scope) or None
            refuse_differencing(groups or [], user, scope)
    method = getattr(queryset, peeled.terminal_attr)
    with statement_timeout():
        value = method(*args, **kwargs)
    result = execute_queryset(value, excluded_fields=excluded_fields, confirm=confirm)
    result.aggregate_groups = groups
    result.estimated_cost = cost if cost is not None else result.estimated_cost
    return result, None, validated


def _orm_error_detail(exc: Exception) -> str:
    """Django's message without its field listing.

    ``FieldError`` for an unknown keyword ends with "Choices are: ...", every
    concrete field of the model, including fields the scope hides. That text
    must not reach the model (repair prompt), the user or the audit log.
    """
    text = str(exc).split("Choices are:", 1)[0].strip()
    return text[:200]


def run_queryset_expression(
    expr: str,
    validator: QuerysetValidator,
    *,
    user: Any,
    scope: ResolvedScope,
    excluded_fields: set[str],
    return_qs: bool = False,
    confirm: bool = False,
) -> tuple[ExecutionResult | None, models.QuerySet | None, str]:
    """Validate, wrap with the row filter, gate cost, then execute.

    Returns ``(result, queryset, expression)``; see ``_run_queryset_expression``.

    An expression that passes validation can still be rejected by Django when
    it is built or run (``Concat`` over mixed field types, an annotation named
    like a model field). Those ``FieldError`` / ``ValueError`` / ``TypeError``
    exceptions become ``AskValidationError(matched_pattern="orm-error")`` so the
    pipeline audits the refusal and can offer the model one repair attempt,
    instead of an unhandled exception leaving ``ask()``.
    """
    try:
        return _run_queryset_expression(
            expr,
            validator,
            user=user,
            scope=scope,
            excluded_fields=excluded_fields,
            return_qs=return_qs,
            confirm=confirm,
        )
    except (FieldError, ValueError, TypeError) as exc:
        raise AskValidationError(
            f"The generated expression was rejected by the ORM: {_orm_error_detail(exc)}",
            matched_pattern="orm-error",
        ) from exc
