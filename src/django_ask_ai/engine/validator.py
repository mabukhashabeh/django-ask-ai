"""AST validator — the security core.

Validates LLM-generated queryset expressions before execution. Everything is
allowlist-based: node types, queryset methods, callables, and lookup paths.
Execution happens in a frozen namespace with empty builtins.

The raw-string pass is defense-in-depth; the AST walk is the real gate.
"""

from __future__ import annotations

import ast
import datetime as _dt
import re
from collections.abc import Iterable
from typing import Any

from ..exceptions import AskValidationError

# -- raw-string forbidden patterns (case-insensitive, defense in depth) ------

FORBIDDEN_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\.\s*delete\s*\(", "delete()"),
    (r"\.\s*update\s*\(", "update()"),
    (r"bulk_update", "bulk_update"),
    (r"bulk_create", "bulk_create"),
    (r"\.\s*create\s*\(", "create()"),
    (r"get_or_create", "get_or_create"),
    (r"update_or_create", "update_or_create"),
    (r"\.\s*save\s*\(", "save()"),
    (r"\.\s*raw\s*\(", "raw()"),
    (r"\.\s*extra\s*\(", "extra()"),
    (r"cursor", "cursor"),
    (r"\bexecute\b", "execute"),
    (r"\beval\s*\(", "eval()"),
    (r"\bexec\s*\(", "exec()"),
    (r"\bcompile\s*\(", "compile()"),
    (r"__import__", "__import__"),
    (r"\bimport\b", "import"),
    (r"\bopen\s*\(", "open()"),
    (r"\bos\s*\.", "os."),
    (r"\bsys\s*\.", "sys."),
    (r"subprocess", "subprocess"),
    (r"\bpickle\b", "pickle"),
    (r"\bglobals\b", "globals"),
    (r"\blocals\b", "locals"),
    (r"\bgetattr\b", "getattr"),
    (r"\bsetattr\b", "setattr"),
    (r"\bdelattr\b", "delattr"),
    (r"\bvars\s*\(", "vars()"),
    (r"\b__\w+__\b", "dunder name"),
    (r"\bbuiltins\b", "builtins"),
    (r"\bbreakpoint\b", "breakpoint"),
    (r"\binput\s*\(", "input()"),
)

_COMPILED_FORBIDDEN = [(re.compile(p, re.IGNORECASE), label) for p, label in FORBIDDEN_PATTERNS]

# -- allowlists ---------------------------------------------------------------

ALLOWED_QS_METHODS = frozenset(
    {
        "filter",
        "exclude",
        "annotate",
        "aggregate",
        "values",
        "values_list",
        "order_by",
        "distinct",
        "count",
        "exists",
        "first",
        "last",
        "earliest",
        "latest",
        "select_related",
        "prefetch_related",
        "only",
        "defer",
        "union",
        "dates",
        "datetimes",
        "all",
        "none",
        "reverse",
    }
)

ALLOWED_CALLABLE_NAMES = frozenset(
    {
        "Q",
        "F",
        "Value",
        "Count",
        "Sum",
        "Avg",
        "Min",
        "Max",
        "StdDev",
        "Variance",
        "Coalesce",
        "Cast",
        "Concat",
        "Length",
        "Lower",
        "Upper",
        "TruncDate",
        "TruncWeek",
        "TruncMonth",
        "TruncQuarter",
        "TruncYear",
        "ExtractYear",
        "ExtractMonth",
        "ExtractQuarter",
        "ExtractDay",
        "ExtractHour",
        "ExtractWeek",
        "Now",
        "timedelta",
        "date",
        "datetime",
        "timezone",
        "Decimal",
    }
)

# -- temporal chains ----------------------------------------------------------
# "created today / last 7 days" questions need value expressions like
# date.today(), timezone.now() - timedelta(days=7), timezone.now().date().
# These are attribute chains rooted at a temporal name, gated by a tiny
# attr allowlist so nothing else on those objects is reachable.

_TEMPORAL_ROOTS = frozenset({"date", "datetime", "timezone"})
_TEMPORAL_ATTRS = frozenset({"today", "now", "date", "time", "localdate", "localtime"})

ALLOWED_NODE_TYPES: tuple[type[ast.AST], ...] = (
    ast.Expression,
    ast.Call,
    ast.Attribute,
    ast.Name,
    ast.Load,
    ast.Constant,
    ast.keyword,
    ast.Subscript,
    ast.Slice,
    ast.List,
    ast.Tuple,
    ast.Dict,
    ast.UnaryOp,
    ast.USub,
    ast.Invert,
    ast.BinOp,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.BitOr,
    ast.BitAnd,
    ast.Starred,
)

# Python 3.8 wraps plain subscript values in ast.Index (removed in 3.9)
if hasattr(ast, "Index"):  # pragma: no cover - version dependent
    ALLOWED_NODE_TYPES = ALLOWED_NODE_TYPES + (ast.Index,)


def _builds_sequence(node: ast.AST) -> bool:
    """True when ``node`` is, or is built from, a str/bytes/list/tuple literal."""
    if isinstance(node, ast.Constant):
        return isinstance(node.value, (str, bytes))
    if isinstance(node, (ast.List, ast.Tuple)):
        return True
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mult)):
        return _builds_sequence(node.left) or _builds_sequence(node.right)
    return False


def _refuse_sequence_repetition(tree: ast.AST) -> None:
    """Refuse ``*`` on a string, list or tuple literal.

    ``"a" * 100_000_000`` or ``["a"] * 10**8`` is built in the application
    process during evaluation, before the ORM sees it: a memory-amplification
    risk from a short expression. Numeric and ORM-expression arithmetic
    (``F("total") * 2``) is unaffected.
    """
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.BinOp)
            and isinstance(node.op, ast.Mult)
            and (_builds_sequence(node.left) or _builds_sequence(node.right))
        ):
            raise AskValidationError(
                "Repeating a string, list or tuple literal with * is not allowed.",
                matched_pattern="sequence-repetition",
            )


def _subscript_slice(node: ast.Subscript) -> ast.AST:
    """node.slice, unwrapping the legacy ast.Index wrapper on Python 3.8."""
    sl = node.slice
    if sl.__class__.__name__ == "Index":
        return sl.value  # type: ignore[attr-defined]
    return sl


# lookup suffixes stripped from the right of a lookup path before allowlist check
LOOKUP_SUFFIXES = frozenset(
    {
        "exact",
        "iexact",
        "contains",
        "icontains",
        "in",
        "gt",
        "gte",
        "lt",
        "lte",
        "startswith",
        "istartswith",
        "endswith",
        "iendswith",
        "range",
        "date",
        "year",
        "iso_year",
        "month",
        "day",
        "week",
        "week_day",
        "iso_week_day",
        "quarter",
        "time",
        "hour",
        "minute",
        "second",
        "isnull",
        "regex",
        "iregex",
        "search",
        "unaccent",
    }
)

# queryset methods / callables whose string arguments and keyword names are
# lookup paths that must be checked against the path allowlist
_PATH_KWARG_METHODS = frozenset({"filter", "exclude"})
# methods whose keyword names are user-chosen aliases, not lookup paths
_ALIAS_KWARG_METHODS = frozenset({"annotate", "aggregate"})
# projections that select every column when called with no field names
_PROJECTION_METHODS = frozenset({"values", "values_list"})
_PATH_STR_METHODS = frozenset(
    {
        "values",
        "values_list",
        "order_by",
        "only",
        "defer",
        "select_related",
        "prefetch_related",
        "distinct",
        "dates",
        "datetimes",
        "earliest",
        "latest",
    }
)
# field-policy contexts (see QuerysetValidator._check_field_policies)
_CTX_OTHER = "other"
_CTX_CONDITION = "condition"
_CTX_AGGREGATE_CALL = "aggregate-call"
_CTX_AGGREGATE = "aggregate"
# aggregates that never return one row's own value (Min/Max do)
_POLICY_AGGREGATES = frozenset({"Count", "Sum", "Avg", "StdDev", "Variance"})

_PATH_CALLABLES = frozenset(
    {
        "Q",
        "F",
        "Count",
        "Sum",
        "Avg",
        "Min",
        "Max",
        "StdDev",
        "Variance",
        "TruncDate",
        "TruncWeek",
        "TruncMonth",
        "TruncQuarter",
        "TruncYear",
        "ExtractYear",
        "ExtractMonth",
        "ExtractQuarter",
        "ExtractDay",
        "ExtractHour",
        "ExtractWeek",
        "Length",
        "Lower",
        "Upper",
    }
)
# helpers that read a positional string as a field reference
# (Coalesce("a", "b") is Coalesce(F("a"), F("b"))); their keyword arguments
# (output_field) are options, and Cast's second argument is the output field
_POSITIONAL_PATH_CALLABLES = frozenset({"Coalesce", "Concat", "Cast"})


class _DateShim(_dt.date):
    """datetime.date whose today() works under empty builtins.

    CPython's C-implemented date.today() lazily imports the time module using
    the calling frame's __builtins__ — which the frozen namespace empties.
    Routing through this Python-level classmethod restores today() without
    granting the sandbox any import machinery.
    """

    @classmethod
    def today(cls) -> _dt.date:
        return _dt.date.today()


class _TimezoneShim:
    """Only the read-only clock functions of django.utils.timezone.

    The validator already restricts attribute access, but exposing a shim
    instead of the module keeps the frozen namespace minimal by construction.
    """

    @staticmethod
    def now() -> _dt.datetime:
        from django.utils import timezone as _tz

        return _tz.now()

    @staticmethod
    def localdate() -> _dt.date:
        from django.utils import timezone as _tz

        return _tz.localdate()

    @staticmethod
    def localtime() -> _dt.datetime:
        from django.utils import timezone as _tz

        return _tz.localtime()


def build_frozen_namespace(models: dict[str, type]) -> dict[str, Any]:
    """Namespace passed to eval: scoped models + allowed ORM callables only."""
    from decimal import Decimal

    from django.db.models import (
        Avg,
        Count,
        F,
        Max,
        Min,
        Q,
        StdDev,
        Sum,
        Value,
        Variance,
    )
    from django.db.models.functions import (
        Cast,
        Coalesce,
        Concat,
        ExtractDay,
        ExtractHour,
        ExtractMonth,
        ExtractQuarter,
        ExtractWeek,
        ExtractYear,
        Length,
        Lower,
        Now,
        TruncDate,
        TruncMonth,
        TruncQuarter,
        TruncWeek,
        TruncYear,
        Upper,
    )

    namespace: dict[str, Any] = {
        "Q": Q,
        "F": F,
        "Value": Value,
        "Count": Count,
        "Sum": Sum,
        "Avg": Avg,
        "Min": Min,
        "Max": Max,
        "StdDev": StdDev,
        "Variance": Variance,
        "Coalesce": Coalesce,
        "Cast": Cast,
        "Concat": Concat,
        "Length": Length,
        "Lower": Lower,
        "Upper": Upper,
        "TruncDate": TruncDate,
        "TruncWeek": TruncWeek,
        "TruncMonth": TruncMonth,
        "TruncQuarter": TruncQuarter,
        "TruncYear": TruncYear,
        "ExtractYear": ExtractYear,
        "ExtractMonth": ExtractMonth,
        "ExtractQuarter": ExtractQuarter,
        "ExtractDay": ExtractDay,
        "ExtractHour": ExtractHour,
        "ExtractWeek": ExtractWeek,
        "Now": Now,
        "timedelta": _dt.timedelta,
        "date": _DateShim,
        "datetime": _dt.datetime,
        "timezone": _TimezoneShim,
        "Decimal": Decimal,
    }
    namespace.update(models)
    return namespace


class QuerysetValidator:
    """Validate one generated expression against scope-derived allowlists.

    ``allowed_models`` maps model class name -> model class (already scoped).
    ``allowed_paths`` is the set of permitted lookup path prefixes for those
    models (own fields plus pathfinder-approved relation paths), with excluded
    and PII fields already removed.

    ``condition_only`` and ``aggregate_only`` are field names with a usage
    policy (see ``_check_field_policies``); a path touching such a field
    anywhere along it is subject to the policy.
    """

    def __init__(
        self,
        allowed_models: dict[str, type],
        allowed_paths: Iterable[str],
        *,
        condition_only: Iterable[str] = (),
        aggregate_only: Iterable[str] = (),
    ) -> None:
        self.allowed_models = dict(allowed_models)
        self.allowed_paths = set(allowed_paths) | {"pk", "id"}
        self.condition_only = frozenset(condition_only)
        self.aggregate_only = frozenset(aggregate_only)
        self._aliases: set[str] = set()

    # -- public API ------------------------------------------------------

    def validate(self, expr: str) -> ast.Expression:
        """Return the parsed tree or raise AskValidationError."""
        expr = expr.strip()
        if not expr:
            raise AskValidationError("Empty expression.", matched_pattern="empty")
        if len(expr) > 4000:
            raise AskValidationError("Expression too long.", matched_pattern="length")

        self._check_forbidden_strings(expr)

        try:
            tree = ast.parse(expr, mode="eval")
        except SyntaxError as exc:
            raise AskValidationError(
                f"Expression is not valid Python: {exc.msg}", matched_pattern="syntax"
            ) from exc
        except ValueError as exc:  # py3.8 raises ValueError for null bytes
            raise AskValidationError(
                f"Expression is not valid Python: {exc}", matched_pattern="syntax"
            ) from exc

        for node in ast.walk(tree):
            if not isinstance(node, ALLOWED_NODE_TYPES):
                raise AskValidationError(
                    f"Disallowed syntax: {type(node).__name__}.",
                    matched_pattern=type(node).__name__,
                )
        _refuse_sequence_repetition(tree)

        self._aliases = self._collect_aliases(tree.body)
        self._check_root(tree.body)
        self._walk(tree.body)
        if self.condition_only or self.aggregate_only:
            self._check_field_policies(tree.body, _CTX_OTHER)
        return tree

    @staticmethod
    def _collect_aliases(node: ast.expr) -> set[str]:
        """Annotation aliases become valid lookup paths within this expression."""
        aliases: set[str] = set()
        for child in ast.walk(node):
            if (
                isinstance(child, ast.Call)
                and isinstance(child.func, ast.Attribute)
                and child.func.attr in _ALIAS_KWARG_METHODS
            ):
                for kw in child.keywords:
                    if kw.arg and not kw.arg.startswith("_"):
                        aliases.add(kw.arg)
        return aliases

    def execute(self, expr: str, models: dict[str, Any] | None = None) -> Any:
        """Validate then evaluate in a frozen, builtins-free namespace.

        ``models`` optionally replaces what each allowed model name is bound
        to (the executor binds row-filtered stand-ins); names are unchanged.
        """
        tree = self.validate(expr)
        code = compile(tree, "<ask-ai>", "eval")
        namespace = build_frozen_namespace(models or self.allowed_models)
        return eval(code, {"__builtins__": {}}, namespace)  # noqa: S307 - gated by validator

    def execute_value(self, expr: str, models: dict[str, Any] | None = None) -> Any:
        """Evaluate an already-validated sub-expression in the sandbox.

        Used by the executor to run terminal-call arguments (e.g. ``Sum("total")``
        or slice literals) that were part of a fully validated parent
        expression. Still runs in the empty-builtins frozen namespace, so even
        without re-validation nothing outside the ORM allowlist is reachable.
        """
        tree = ast.parse(expr.strip(), mode="eval")
        for node in ast.walk(tree):
            if not isinstance(node, ALLOWED_NODE_TYPES):
                raise AskValidationError(
                    f"Disallowed syntax in argument: {type(node).__name__}.",
                    matched_pattern=type(node).__name__,
                )
        _refuse_sequence_repetition(tree)
        code = compile(tree, "<ask-ai>", "eval")
        namespace = build_frozen_namespace(models or self.allowed_models)
        return eval(code, {"__builtins__": {}}, namespace)  # noqa: S307 - gated by validator

    # -- raw-string pass ---------------------------------------------------

    @staticmethod
    def _check_forbidden_strings(expr: str) -> None:
        for pattern, label in _COMPILED_FORBIDDEN:
            if pattern.search(expr):
                raise AskValidationError(f"Blocked pattern: {label}.", matched_pattern=label)

    # -- structural checks -------------------------------------------------

    def _check_root(self, node: ast.expr) -> None:
        """The expression must be a chain rooted at ``<Model>.objects``."""
        if not self._roots_at_objects(node):
            raise AskValidationError(
                "Expression must start from <Model>.objects for a model in your scope.",
                matched_pattern="root",
            )

    def _roots_at_objects(self, node: ast.expr) -> bool:
        while True:
            if isinstance(node, ast.Call):
                node = node.func
            elif isinstance(node, ast.Subscript):
                node = node.value
            elif isinstance(node, ast.Attribute):
                if (
                    node.attr == "objects"
                    and isinstance(node.value, ast.Name)
                    and node.value.id in self.allowed_models
                ):
                    return True
                node = node.value
            else:
                return False

    def _walk(self, node: ast.expr) -> None:
        for child in ast.walk(node):
            if isinstance(child, ast.Name):
                self._check_name(child)
            elif isinstance(child, ast.Attribute):
                self._check_attribute(child)
            elif isinstance(child, ast.Call):
                self._check_call(child)
            elif isinstance(child, ast.Subscript):
                self._check_subscript(child)
            elif isinstance(child, ast.Constant):
                self._check_constant(child)
            elif isinstance(child, ast.keyword):
                if child.arg is None:
                    raise AskValidationError(
                        "**kwargs unpacking is not allowed.", matched_pattern="kwargs"
                    )

    def _check_name(self, node: ast.Name) -> None:
        name = node.id
        if name.startswith("_"):
            raise AskValidationError(
                f"Underscored name {name!r} is not allowed.", matched_pattern=name
            )
        if name not in self.allowed_models and name not in ALLOWED_CALLABLE_NAMES:
            raise AskValidationError(
                f"Unknown name {name!r}; only scoped models and ORM helpers are allowed.",
                matched_pattern=name,
            )

    def _check_attribute(self, node: ast.Attribute) -> None:
        attr = node.attr
        if attr.startswith("_"):
            raise AskValidationError(
                f"Underscored attribute {attr!r} is not allowed.", matched_pattern=attr
            )
        if self._is_temporal_chain(node):
            return
        if isinstance(node.value, ast.Name):
            # only <Model>.objects is a legal Name.attr access
            if node.value.id in self.allowed_models:
                if attr != "objects":
                    raise AskValidationError(
                        f"Only .objects may be accessed on a model (got .{attr}).",
                        matched_pattern=attr,
                    )
                return
            raise AskValidationError(
                f"Attribute access on {node.value.id!r} is not allowed.",
                matched_pattern=f"{node.value.id}.{attr}",
            )
        # method access on an expression: must be an allowed queryset method
        if attr == "objects":
            return
        if attr not in ALLOWED_QS_METHODS:
            raise AskValidationError(
                f"Queryset method {attr!r} is not allowed.", matched_pattern=attr
            )

    def _is_temporal_chain(self, node: ast.Attribute) -> bool:
        """True for date.today / timezone.now().date() style value chains.

        Every attribute in the chain must be in the temporal allowlist and the
        chain must root at a temporal helper name — never at a model or
        queryset, so no ORM surface is exposed through this exemption.
        """
        current: ast.AST = node
        while True:
            if isinstance(current, ast.Attribute):
                if current.attr not in _TEMPORAL_ATTRS:
                    return False
                current = current.value
            elif isinstance(current, ast.Call):
                current = current.func
            elif isinstance(current, ast.Name):
                return current.id in _TEMPORAL_ROOTS and current.id not in self.allowed_models
            else:
                return False

    def _check_call(self, node: ast.Call) -> None:
        func = node.func
        if isinstance(func, ast.Name):
            if func.id not in ALLOWED_CALLABLE_NAMES:
                raise AskValidationError(
                    f"Callable {func.id!r} is not allowed.", matched_pattern=func.id
                )
            if func.id in _PATH_CALLABLES:
                self._check_path_args(node)
            elif func.id in _POSITIONAL_PATH_CALLABLES:
                self._check_positional_path_args(node)
            if func.id == "Q":
                self._refuse_tuple_lookups(node)
        elif isinstance(func, ast.Attribute):
            method = func.attr
            if method in _PATH_KWARG_METHODS:
                self._check_path_kwargs(node)
                self._check_path_args_q_only(node)
                self._refuse_tuple_lookups(node)
            elif method in _ALIAS_KWARG_METHODS:
                self._check_alias_kwargs(node)
            elif method in _PATH_STR_METHODS:
                if method in _PROJECTION_METHODS:
                    self._refuse_whole_row_projection(node)
                self._check_path_args(node)
        else:
            raise AskValidationError(
                "Only direct calls are allowed.", matched_pattern="indirect-call"
            )

    def _check_subscript(self, node: ast.Subscript) -> None:
        sl = _subscript_slice(node)
        if isinstance(sl, ast.Slice):
            for bound in (sl.lower, sl.upper):
                if bound is None:
                    continue
                if not (
                    isinstance(bound, ast.Constant)
                    and isinstance(bound.value, int)
                    and bound.value >= 0
                ):
                    raise AskValidationError(
                        "Slices must use non-negative integer literals.",
                        matched_pattern="slice",
                    )
            if sl.step is not None:
                raise AskValidationError(
                    "Slice steps are not allowed.", matched_pattern="slice-step"
                )
        elif isinstance(sl, ast.Constant):
            if not (isinstance(sl.value, int) and sl.value >= 0):
                raise AskValidationError(
                    "Indexing must use a non-negative integer literal.",
                    matched_pattern="index",
                )
        else:
            raise AskValidationError(
                "Dynamic subscripts are not allowed.", matched_pattern="subscript"
            )

    @staticmethod
    def _check_constant(node: ast.Constant) -> None:
        if isinstance(node.value, bytes):
            raise AskValidationError("Bytes literals are not allowed.", matched_pattern="bytes")
        if node.value is Ellipsis:
            raise AskValidationError("Ellipsis is not allowed.", matched_pattern="ellipsis")

    # -- lookup path checks --------------------------------------------------

    def _check_path_kwargs(self, node: ast.Call) -> None:
        for kw in node.keywords:
            if kw.arg is not None:
                self._require_valid_path(kw.arg)

    @staticmethod
    def _check_alias_kwargs(node: ast.Call) -> None:
        for kw in node.keywords:
            if kw.arg is None:
                raise AskValidationError(
                    "**kwargs unpacking is not allowed.", matched_pattern="kwargs"
                )
            if kw.arg.startswith("_") or not kw.arg.isidentifier():
                raise AskValidationError(
                    f"Annotation alias {kw.arg!r} is not allowed.", matched_pattern=kw.arg
                )

    def _check_path_args_q_only(self, node: ast.Call) -> None:
        # positional args to filter/exclude must be Q()/expression objects,
        # already validated as calls; nothing extra to do here.
        for arg in node.args:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                raise AskValidationError(
                    "String positional arguments to filter/exclude are not allowed.",
                    matched_pattern=str(arg.value),
                )

    def _refuse_whole_row_projection(self, node: ast.Call) -> None:
        # values() / values_list() with no field names select every concrete
        # column; their tuple and single-dict results bypass excluded-field
        # stripping, so the fields must be named (and path-checked) instead
        if not node.args and all(kw.arg in self._NON_PATH_KWARGS for kw in node.keywords):
            method = node.func.attr  # type: ignore[attr-defined]
            raise AskValidationError(
                f"{method}() must name the fields to return, e.g. "
                f"{method}('status', 'total').",
                matched_pattern="whole-row",
            )

    @staticmethod
    def _refuse_tuple_lookups(node: ast.Call) -> None:
        # Q(("field__lookup", value)) and filter(("field__lookup", value)) are
        # lookups too; keyword form is the only one the path checks read
        for arg in node.args:
            if isinstance(arg, (ast.Tuple, ast.List, ast.Set, ast.Dict)):
                raise AskValidationError(
                    "Lookups must be keyword arguments (field__lookup=value); "
                    "(lookup, value) tuples are not allowed.",
                    matched_pattern="tuple-lookup",
                )

    def _check_positional_path_args(self, node: ast.Call) -> None:
        func = node.func
        args = node.args[:1] if isinstance(func, ast.Name) and func.id == "Cast" else node.args
        for arg in args:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                self._require_valid_path(arg.value)

    # literal args that are modes/kinds, not lookup paths
    _NON_PATH_LITERALS = frozenset({"year", "month", "week", "day", "hour", "minute", "second"})
    # kwargs of values_list/dates/etc. that are options, not paths
    _NON_PATH_KWARGS = frozenset({"flat", "named"})

    def _check_path_args(self, node: ast.Call) -> None:
        for arg in node.args:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                value = arg.value.lstrip("-")
                if value in self._NON_PATH_LITERALS:
                    continue
                self._require_valid_path(value)
        for kw in node.keywords:
            if kw.arg is not None and kw.arg not in self._NON_PATH_KWARGS:
                self._require_valid_path(kw.arg)

    def _require_valid_path(self, path: str) -> None:
        if not path:
            raise AskValidationError("Empty lookup path.", matched_pattern="path")
        # exact matches (including annotation aliases) win before suffix stripping
        if path in self.allowed_paths or path in self._aliases:
            return
        if path.startswith("_") or "___" in path:
            raise AskValidationError(f"Lookup path {path!r} is not allowed.", matched_pattern=path)
        parts = path.split("__")
        if any(p.startswith("_") or not p for p in parts):
            raise AskValidationError(f"Lookup path {path!r} is not allowed.", matched_pattern=path)
        # strip lookup suffixes from the right, then check the base path
        while parts and parts[-1] in LOOKUP_SUFFIXES:
            parts = parts[:-1]
        base = "__".join(parts)
        if not base:
            # e.g. bare "isnull" — nonsensical, reject
            raise AskValidationError(
                f"Lookup path {path!r} has no field component.", matched_pattern=path
            )
        if base not in self.allowed_paths and base not in self._aliases:
            raise AskValidationError(
                f"Lookup path {base!r} is outside your scope.", matched_pattern=base
            )

    # -- per-field usage policies ----------------------------------------------

    def _check_field_policies(self, node: ast.AST, ctx: str) -> None:
        """Check where condition-only / aggregate-only fields are referenced.

        Walks the tree top-down carrying a context: ``condition`` inside
        filter()/exclude()/Q(), ``aggregate`` inside a Count/Sum/Avg/StdDev/
        Variance call that is itself inside ``.aggregate()``, ``other``
        everywhere else (values, order_by, annotate, Min/Max, ...).

        - condition-only fields are allowed only in ``condition`` context;
        - aggregate-only fields are allowed only in ``aggregate`` context.

        Only lookup-path positions are checked (keyword names of filter/
        exclude/Q and string arguments of path methods and helpers), never
        plain string values such as ``status="total"``.
        """
        if isinstance(node, ast.Call):
            self._check_policy_call(node, ctx)
            return
        for child in ast.iter_child_nodes(node):
            self._check_field_policies(child, ctx)

    def _check_policy_call(self, node: ast.Call, ctx: str) -> None:
        func = node.func
        if isinstance(func, ast.Attribute):
            # the receiver (the queryset chain to the left) keeps the outer context
            self._check_field_policies(func.value, ctx)
            method = func.attr
            if method in _PATH_KWARG_METHODS:
                inner = _CTX_CONDITION
                for kw in node.keywords:
                    if kw.arg is not None:
                        self._require_policy(kw.arg, inner)
            elif method == "aggregate":
                inner = _CTX_AGGREGATE_CALL
            else:
                inner = _CTX_OTHER
                if method in _PATH_STR_METHODS:
                    self._policy_path_args(node, inner)
        elif isinstance(func, ast.Name):
            name = func.id
            if name == "Q":
                inner = _CTX_CONDITION
                for kw in node.keywords:
                    if kw.arg is not None:
                        self._require_policy(kw.arg, inner)
            elif name in _POLICY_AGGREGATES and ctx in (_CTX_AGGREGATE_CALL, _CTX_AGGREGATE):
                inner = _CTX_AGGREGATE
            elif ctx == _CTX_CONDITION:
                inner = _CTX_CONDITION
            elif ctx == _CTX_AGGREGATE and name not in _PATH_CALLABLES - {"F"}:
                # arithmetic helpers / F() inside Sum(...) stay aggregated
                inner = _CTX_AGGREGATE
            else:
                inner = _CTX_OTHER
            if (name in _PATH_CALLABLES and name != "Q") or name in _POSITIONAL_PATH_CALLABLES:
                self._policy_path_args(node, inner)
        else:  # pragma: no cover - rejected earlier by _check_call
            inner = _CTX_OTHER
        for arg in node.args:
            self._check_field_policies(arg, inner)
        for kw in node.keywords:
            # filter=Q(...) inside an aggregate is a condition on rows
            self._check_field_policies(kw.value, inner)

    def _policy_path_args(self, node: ast.Call, ctx: str) -> None:
        for arg in node.args:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                value = arg.value.lstrip("-")
                if value not in self._NON_PATH_LITERALS:
                    self._require_policy(value, ctx)

    def _require_policy(self, path: str, ctx: str) -> None:
        segments = set(path.split("__"))
        hit = segments & self.condition_only
        if hit and ctx != _CTX_CONDITION:
            field_name = min(hit)
            raise AskValidationError(
                f"Field {field_name!r} is condition-only: it may be used in "
                "filter()/exclude()/Q() but its values are never returned, "
                "ordered on or aggregated.",
                matched_pattern="condition-only",
            )
        hit = segments & self.aggregate_only
        if hit and ctx != _CTX_AGGREGATE:
            field_name = min(hit)
            raise AskValidationError(
                f"Field {field_name!r} is aggregate-only: it may be used only "
                "inside Count/Sum/Avg/StdDev/Variance in .aggregate().",
                matched_pattern="aggregate-only",
            )
