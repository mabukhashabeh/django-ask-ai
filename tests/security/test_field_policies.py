"""Per-field policies: condition-only and aggregate-only fields.

A condition-only field may be used to *select* rows (filter/exclude/Q) but its
values are never returned, ordered on or aggregated. An aggregate-only field
may only appear inside Count/Sum/Avg/StdDev/Variance in ``.aggregate()``; it
can't be filtered on, returned, ordered on, annotated per row, or passed to
Min/Max (which return one row's real value). Both are enforced by the AST
validator and stripped from returned rows, independent of the model.
"""

import copy

import pytest
from django.conf import settings
from django.test import override_settings

from django_ask_ai.conf import ask_settings
from django_ask_ai.engine.validator import QuerysetValidator
from django_ask_ai.exceptions import AskConfigError, AskValidationError

pytestmark = [pytest.mark.security, pytest.mark.django_db]

PATHS = {
    "id",
    "status",
    "total",
    "internal_margin",
    "created_at",
    "customer",
    "customer__country",
    "orders",
    "orders__total",
    "orders__internal_margin",
    "name",
    "country",
}


@pytest.fixture
def validator():
    from tests.testapp.models import Customer, Order

    return QuerysetValidator(
        {"Order": Order, "Customer": Customer},
        PATHS,
        condition_only={"internal_margin"},
        aggregate_only={"total"},
    )


# -- condition-only ----------------------------------------------------------


@pytest.mark.parametrize(
    "expr",
    [
        "Order.objects.filter(internal_margin__gt=5).count()",
        "Order.objects.exclude(internal_margin__lte=0).values('status')",
        "Order.objects.filter(Q(internal_margin__gt=1) | Q(status='paid')).count()",
        "Order.objects.filter(internal_margin__gt=1).aggregate(n=Count('id'))",
        "Customer.objects.filter(orders__internal_margin__gt=2).values('name')",
        "Order.objects.filter(internal_margin__gt=F('internal_margin')).count()",
        # a string *value* equal to the field name is not a field reference
        "Order.objects.filter(status='internal_margin').count()",
    ],
)
def test_condition_only_allowed_in_conditions(expr, validator):
    validator.validate(expr)


@pytest.mark.parametrize(
    "expr",
    [
        "Order.objects.values('internal_margin')",
        "Order.objects.values_list('status', 'internal_margin')",
        "Order.objects.order_by('-internal_margin')[:1]",
        "Order.objects.aggregate(Sum('internal_margin'))",
        "Order.objects.aggregate(m=Max('internal_margin'))",
        "Order.objects.annotate(m=F('internal_margin')).values('m')",
        "Order.objects.only('internal_margin')",
        "Order.objects.latest('internal_margin')",
        "Customer.objects.values('orders__internal_margin')",
        "Order.objects.filter(id__in=Order.objects.values('internal_margin')).count()",
    ],
)
def test_condition_only_refused_elsewhere(expr, validator):
    with pytest.raises(AskValidationError) as exc:
        validator.validate(expr)
    assert exc.value.matched_pattern == "condition-only"
    assert "internal_margin" in str(exc.value)


# -- aggregate-only ------------------------------------------------------------


@pytest.mark.parametrize(
    "expr",
    [
        "Order.objects.aggregate(Sum('total'))",
        "Order.objects.aggregate(avg=Avg('total'), n=Count('total'))",
        "Order.objects.filter(status='paid').aggregate(s=Sum('total'))",
        "Customer.objects.aggregate(s=Sum('orders__total'))",
        "Order.objects.aggregate(v=Variance('total'), d=StdDev('total'))",
    ],
)
def test_aggregate_only_allowed_inside_aggregate(expr, validator):
    validator.validate(expr)


@pytest.mark.parametrize(
    "expr",
    [
        "Order.objects.filter(total__gt=100).count()",
        "Order.objects.values('total')",
        "Order.objects.order_by('total')[:1]",
        # per-row (or per-group) sums can reveal single values
        "Order.objects.values('id').annotate(s=Sum('total'))",
        # Min/Max return one row's real value
        "Order.objects.aggregate(Max('total'))",
        "Order.objects.aggregate(Min('total'))",
        "Customer.objects.values('orders__total')",
        "Order.objects.exclude(Q(total__lt=10)).count()",
    ],
)
def test_aggregate_only_refused_elsewhere(expr, validator):
    with pytest.raises(AskValidationError) as exc:
        validator.validate(expr)
    assert exc.value.matched_pattern == "aggregate-only"
    assert "total" in str(exc.value)


def test_no_policies_keeps_old_behaviour():
    from tests.testapp.models import Order

    plain = QuerysetValidator({"Order": Order}, PATHS)
    plain.validate("Order.objects.values('internal_margin', 'total')")
    plain.validate("Order.objects.filter(total__gt=1).aggregate(Max('total'))")


# -- configuration ---------------------------------------------------------------


def _ask_ai_with(**default_scope_extra):
    cfg = copy.deepcopy(settings.ASK_AI)
    cfg["SCOPES"]["default"] = {**cfg["SCOPES"]["default"], **default_scope_extra}
    return cfg


def test_config_rejects_non_list():
    cfg = _ask_ai_with(condition_only="internal_margin")
    with override_settings(ASK_AI=cfg), pytest.raises(AskConfigError, match="condition_only"):
        ask_settings.validate()


def test_config_rejects_field_in_both_lists():
    cfg = _ask_ai_with(condition_only=["total"], aggregate_only=["total"])
    with override_settings(ASK_AI=cfg), pytest.raises(AskConfigError, match="both"):
        ask_settings.validate()


def test_scope_carries_policies():
    from django_ask_ai.context.scopes import build_scope

    cfg = _ask_ai_with(condition_only=["internal_margin"], aggregate_only=["order__total"])
    with override_settings(ASK_AI=cfg):
        ask_settings.validate()
        scope = build_scope("default")
    assert scope.condition_only_field_names() == {"internal_margin"}
    assert scope.aggregate_only_field_names() == {"total"}
    assert scope.output_hidden_field_names() >= {"internal_margin", "total"}
    # the fields stay visible to the model so it can filter / aggregate on them
    assert "internal_margin" not in scope.excluded_field_names()
    assert "policy" in scope.field_policy_note().lower()


# -- end to end ------------------------------------------------------------------


def _ask(expr, user, question="how are orders doing"):
    from django_ask_ai.testing import mock_llm
    from tests.testapp.models import Order

    with mock_llm(returns=[{"type": "queryset_expr", "value": expr}]):
        return Order.objects.ask(question, user=user)


# testapp's Order already excludes internal_margin at model level, so the
# end-to-end tests make status condition-only instead
POLICY = {"condition_only": ["status"], "aggregate_only": ["total"]}


def test_rows_never_carry_policy_fields(superuser, shop_data):
    with override_settings(ASK_AI=_ask_ai_with(**POLICY)):
        result = _ask("Order.objects.filter(status='paid')", superuser)
    assert not result.blocked, result.answer
    rows = result.payload
    assert len(rows) == 1
    assert "status" not in rows[0] and "total" not in rows[0]
    assert "100" not in result.answer


def test_aggregate_only_answer_runs(superuser, shop_data):
    with override_settings(ASK_AI=_ask_ai_with(**POLICY)):
        result = _ask("Order.objects.aggregate(s=Sum('total'))", superuser)
    assert not result.blocked, result.answer
    assert float(result.payload["s"]) == 425.0


def test_policy_refusal_is_audited(superuser, shop_data):
    from django_ask_ai.models import AskLog

    with override_settings(ASK_AI=_ask_ai_with(**POLICY)):
        result = _ask("Order.objects.values('status', 'total')", superuser)
    assert result.blocked
    log = AskLog.objects.get(pk=result.audit_id)
    assert log.blocked
    assert log.error_class == "AskValidationError"
