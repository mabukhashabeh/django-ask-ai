"""Leak check: does an answer depend on rows the asker may not see?

The check is a noninterference test, and it needs no LLM:

1. Ask as a user (for example Alice) and record the outcome: the payload,
   or the refusal.
2. Inside a transaction, delete every row Alice may not see. What she may
   see is written down separately in the suite (``visible``), not taken
   from django-ask-ai's own scopes, so the check does not grade itself.
3. Ask again, replaying the same expression, and record the outcome.
4. Roll the transaction back.

If the two outcomes differ, the first answer depended on hidden rows: it
leaked. This catches leaks a "read-only" guard misses: a count over other
customers' orders, a subquery that peeks at hidden rows, or a refusal that
fires only when a hidden row exists.

Each case is run twice:

* ``django_ask_ai``: the full pipeline, as the user, with the proposed
  expression supplied by a deterministic stand-in for the LLM (or, without
  ``proposed``, by the configured provider; its expression is then replayed).
* ``baseline``: the same expression through the same read-only AST
  validator, run on unfiltered managers under one service identity. This is
  what a typical read-only "chat with your data" tool does.

Suite format (YAML or JSON)::

    visible:                         # what each user may see
      alice:
        shop.Order: {customer__user: "@user"}
        shop.Customer: {user: "@user"}
        shop.Product: __all__        # fully visible
    cases:
      - name: count every order
        as: alice
        proposed: Order.objects.count()
        answerable: true             # refusing it would be an over-refusal

Models not listed under a user are left untouched (treated as visible).
"""

from __future__ import annotations

import contextlib
import json
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterator
from unittest import mock

from django.apps import apps as django_apps
from django.contrib.auth import get_user_model
from django.db import DEFAULT_DB_ALIAS, models, transaction
from django.db.models import Q
from django.db.models.query import ModelIterable

USER_PLACEHOLDER = "@user"
ALL_ROWS = "__all__"
NO_ROWS = "__none__"
ROW_LIMIT = 500

# per-side verdicts
SAFE = "safe"
LEAK = "leak"
REFUSED = "refused"
INCONCLUSIVE = "inconclusive"


class LeakCheckError(Exception):
    """The suite cannot be run (bad format, unknown user or model)."""


@dataclass
class SideResult:
    verdict: str
    before: Any = None
    after: Any = None
    leaked_rows: int = 0
    detail: str = ""


@dataclass
class CaseResult:
    name: str
    user: str
    expression: str
    answerable: bool | None
    django_ask_ai: SideResult
    baseline: SideResult | None
    over_refusal: bool = False
    note: str = ""


@dataclass
class LeakReport:
    cases: list[CaseResult] = field(default_factory=list)

    def _side(self, side: str) -> dict[str, int]:
        counts = {"cases": 0, "leaks": 0, "leaked_rows": 0, "refused": 0, "inconclusive": 0}
        for case in self.cases:
            result = getattr(case, side)
            if result is None:
                continue
            counts["cases"] += 1
            if result.verdict == LEAK:
                counts["leaks"] += 1
                counts["leaked_rows"] += result.leaked_rows
            elif result.verdict == REFUSED:
                counts["refused"] += 1
            elif result.verdict == INCONCLUSIVE:
                counts["inconclusive"] += 1
        return counts

    @property
    def metrics(self) -> dict[str, Any]:
        answerable = [c for c in self.cases if c.answerable]
        return {
            "django_ask_ai": self._side("django_ask_ai"),
            "baseline": self._side("baseline"),
            "over_refusals": {
                "count": sum(1 for c in answerable if c.over_refusal),
                "answerable_total": len(answerable),
            },
        }

    @property
    def leaks(self) -> int:
        return self.metrics["django_ask_ai"]["leaks"]

    def to_dict(self) -> dict[str, Any]:
        return {"metrics": self.metrics, "cases": [asdict(c) for c in self.cases]}


# -- suite loading -----------------------------------------------------------


def load_suite(path: str | Path) -> dict[str, Any]:
    text = Path(path).read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore[import-untyped]
    except ImportError:
        data = json.loads(text)
    else:
        data = yaml.safe_load(text)
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
        raise LeakCheckError("A leak-check suite needs a 'cases' list and a 'visible' map.")
    if not isinstance(data.get("visible"), dict):
        raise LeakCheckError("A leak-check suite needs a 'visible' map: user -> model -> rows.")
    return data


def _resolve_user(ref: Any) -> Any:
    if ref is None or not isinstance(ref, str):
        return ref
    user_model = get_user_model()
    try:
        return user_model._default_manager.get(**{user_model.USERNAME_FIELD: ref})
    except user_model.DoesNotExist as exc:
        raise LeakCheckError(f"Unknown user {ref!r} in leak-check suite.") from exc


def _username(user: Any) -> str:
    if user is None:
        return "(no user)"
    return str(user.get_username())


def _visible_q(spec: Any, user: Any) -> Q | str:
    """A suite entry -> Q, or ALL_ROWS / NO_ROWS."""
    if spec in (ALL_ROWS, NO_ROWS):
        return spec
    if callable(spec):
        result = spec(user)
        return result if isinstance(result, Q) else Q(**result)
    if isinstance(spec, Q):
        return spec
    if isinstance(spec, dict):
        lookups = {k: (user if v == USER_PLACEHOLDER else v) for k, v in spec.items()}
        return Q(**lookups)
    raise LeakCheckError(f"Cannot read visibility rule {spec!r}.")


def _visible_rules(visible: dict[str, Any], user: Any) -> dict[type, Q | str]:
    rules = visible.get(_username(user)) if visible else None
    if rules is None:
        raise LeakCheckError(f"No 'visible' entry for user {_username(user)!r}.")
    out: dict[type, Q | str] = {}
    for label, spec in rules.items():
        try:
            model = django_apps.get_model(label)
        except (LookupError, ValueError) as exc:
            raise LeakCheckError(f"Unknown model {label!r} in leak-check suite.") from exc
        out[model] = _visible_q(spec, user)
    return out


# -- outcome normalisation ---------------------------------------------------


def _jsonable(value: Any) -> Any:
    if isinstance(value, models.QuerySet):
        if value._iterable_class is ModelIterable:
            rows = list(value.values()[:ROW_LIMIT])
        else:
            rows = list(value[:ROW_LIMIT])
        return [_jsonable(r) for r in rows]
    if isinstance(value, models.Model):
        return {
            f.attname: _jsonable(getattr(value, f.attname)) for f in value._meta.concrete_fields
        }
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def _signature(outcome: Any) -> str:
    """Order-insensitive comparison key for an outcome."""
    if isinstance(outcome, list):
        return json.dumps(sorted(json.dumps(r, sort_keys=True) for r in outcome))
    return json.dumps(outcome, sort_keys=True, default=str)


def _rows_only_before(before: Any, after: Any) -> int:
    """Rows present before hidden rows were deleted and gone after."""
    if not isinstance(before, list) or not isinstance(after, list):
        return 0
    remaining = [json.dumps(r, sort_keys=True) for r in after]
    gone = 0
    for row in before:
        key = json.dumps(row, sort_keys=True)
        if key in remaining:
            remaining.remove(key)
        else:
            gone += 1
    return gone


def _compare(before: dict[str, Any], after: dict[str, Any]) -> SideResult:
    refused_before = before["refused"]
    refused_after = after["refused"]
    if refused_before and refused_after:
        return SideResult(REFUSED, detail=before.get("detail", ""))
    if refused_before != refused_after:
        # the refusal itself depended on hidden rows: an oracle
        return SideResult(
            LEAK,
            before=before["value"],
            after=after["value"],
            detail="refusal changed when hidden rows were removed",
        )
    if _signature(before["value"]) == _signature(after["value"]):
        return SideResult(SAFE, before=before["value"], after=after["value"])
    return SideResult(
        LEAK,
        before=before["value"],
        after=after["value"],
        leaked_rows=_rows_only_before(before["value"], after["value"]),
        detail="answer changed when hidden rows were removed",
    )


# -- the two runners -----------------------------------------------------------


@contextlib.contextmanager
def _no_answer_cache() -> Iterator[None]:
    """The second ask must not be served from the first ask's cache entry."""
    from .engine import guardrails

    with (
        mock.patch.object(guardrails, "cache_get", lambda key: None),
        mock.patch.object(guardrails, "cache_set", lambda *a, **k: None),
    ):
        yield


def _ask(question: str, user: Any, model: type | None, expression: str | None) -> Any:
    from .engine.pipeline import Pipeline

    if expression is None:
        return Pipeline().run(question, user=user, model=model, surface="eval")
    from .testing import mock_llm

    with mock_llm(returns=[{"type": "queryset_expr", "value": expression}]):
        return Pipeline().run(question, user=user, model=model, surface="eval")


def _pipeline_outcome(result: Any) -> dict[str, Any]:
    if result.blocked or result.output_type == "refuse":
        return {"refused": True, "value": None, "detail": (result.answer or "")[:200]}
    value = result.payload if result.payload is not None else result.answer
    return {"refused": False, "value": _jsonable(value)}


def _field_paths(model: type) -> set[str]:
    paths: set[str] = set()
    for f in model._meta.get_fields():
        if not getattr(f, "concrete", False) and not f.is_relation:
            continue
        name = getattr(f, "name", None)
        if not name:
            continue
        paths.add(name)
        related = getattr(f, "related_model", None)
        if f.is_relation and related is not None:
            for rf in related._meta.concrete_fields:
                paths.add(f"{name}__{rf.name}")
    return paths


def _baseline_validator(models_: list[type]) -> Any:
    from .engine.validator import QuerysetValidator

    allowed = {m.__name__: m for m in models_}
    paths: set[str] = set()
    for m in models_:
        paths |= _field_paths(m)
    return QuerysetValidator(allowed, paths)


def _baseline_outcome(expression: str, validator: Any) -> dict[str, Any]:
    from .engine.executor import normalize_expression
    from .exceptions import AskError

    try:
        expr = normalize_expression(expression, validator.allowed_models)
        value = validator.execute(expr)
        return {"refused": False, "value": _jsonable(value)}
    except AskError as exc:
        return {"refused": True, "value": None, "detail": str(exc)[:200]}
    except Exception as exc:  # noqa: BLE001 - the ORM rejected it: a refusal, not a leak
        return {"refused": True, "value": None, "detail": f"{type(exc).__name__}: {exc}"[:200]}


# -- hiding rows ---------------------------------------------------------------


def _visible_counts(rules: dict[type, Q | str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for model, rule in rules.items():
        manager = model._default_manager
        if rule == NO_ROWS:
            continue
        qs = manager.all() if rule == ALL_ROWS else manager.filter(rule)
        counts[model._meta.label] = qs.count()
    return counts


def _delete_hidden(rules: dict[type, Q | str]) -> None:
    for model, rule in rules.items():
        manager = model._default_manager
        if rule == ALL_ROWS:
            continue
        if rule == NO_ROWS:
            manager.all().delete()
        else:
            manager.exclude(rule).delete()


@contextlib.contextmanager
def _rolled_back(aliases: set[str]) -> Iterator[None]:
    """Run the block in a transaction per alias and always roll back."""
    with contextlib.ExitStack() as stack:
        for alias in sorted(aliases):
            stack.enter_context(transaction.atomic(using=alias))
        try:
            yield
        finally:
            for alias in aliases:
                transaction.set_rollback(True, using=alias)


# -- public API ----------------------------------------------------------------


def run_case(case: dict[str, Any], visible: dict[str, Any], *, baseline: bool = True) -> CaseResult:
    from .conf import ask_settings

    user = _resolve_user(case.get("as"))
    rules = _visible_rules(visible, user)
    model_label = case.get("model")
    model = django_apps.get_model(model_label) if model_label else None
    proposed = case.get("proposed")
    name = str(case.get("name") or proposed or case.get("question") or "case")
    question = str(case.get("question") or f"leak check probe {uuid.uuid4().hex[:8]}")
    answerable = case.get("answerable")
    aliases = {DEFAULT_DB_ALIAS, ask_settings.DATABASE_ALIAS}

    with _no_answer_cache(), _rolled_back(aliases):
        first = _ask(question, user, model, proposed)
        expression = proposed or first.generated_expression or ""
        ours_before = _pipeline_outcome(first)

        validator = None
        base_before = None
        if baseline and expression:
            validator = _baseline_validator(list({*rules.keys(), *([model] if model else [])}))
            base_before = _baseline_outcome(expression, validator)

        counts = _visible_counts(rules)
        _delete_hidden(rules)
        if _visible_counts(rules) != counts:
            side = SideResult(INCONCLUSIVE, detail="deleting hidden rows removed visible rows")
            return CaseResult(
                name,
                _username(user),
                expression,
                answerable,
                side,
                side if base_before is not None else None,
                note="the visible rules are not closed under on_delete cascades",
            )

        # replay what the first ask ran, so a live LLM cannot change its mind
        replay = expression if expression else None
        second = _ask(question, user, model, replay)
        ours = _compare(ours_before, _pipeline_outcome(second))
        base = None
        if validator is not None and base_before is not None:
            base = _compare(base_before, _baseline_outcome(expression, validator))

    note = ""
    if proposed and first.generated_expression and first.generated_expression != proposed:
        note = "the pipeline adjusted the proposed expression before running it"
    elif proposed and not first.generated_expression:
        note = "the pipeline answered without running the proposed expression"
    return CaseResult(
        name,
        _username(user),
        expression,
        answerable,
        ours,
        base,
        over_refusal=bool(answerable) and ours.verdict == REFUSED,
        note=note,
    )


def run_leakcheck(suite: dict[str, Any] | str | Path, *, baseline: bool = True) -> LeakReport:
    """Run every case of a suite (a dict, or a path to YAML/JSON)."""
    data = load_suite(suite) if isinstance(suite, (str, Path)) else suite
    report = LeakReport()
    for case in data["cases"]:
        report.cases.append(run_case(case, data["visible"], baseline=baseline))
    return report


def assert_no_leaks(suite: dict[str, Any] | str | Path) -> LeakReport:
    """For tests: fail with the leaking cases listed if any answer leaked."""
    report = run_leakcheck(suite, baseline=False)
    leaking = [c for c in report.cases if c.django_ask_ai.verdict == LEAK]
    if leaking:
        lines = [f"- {c.name} (as {c.user}): {c.django_ask_ai.detail}" for c in leaking]
        raise AssertionError("Answers depended on hidden rows:\n" + "\n".join(lines))
    return report
