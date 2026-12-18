"""Minimum group size for aggregate-only fields.

An aggregate over one row is that row's value, so an aggregate-only field
must be combined over at least ``min_group_size`` values (default 3) before
its aggregate is returned. The aggregate's own ``filter=`` and ``distinct=``
count, an empty group is allowed (its aggregate is None), and aggregate-only
fields in any non-terminal ``.aggregate()`` are refused because they would
run before the check.

shop_data has four orders: totals 100 (paid), 50 (pending), 200 (shipped),
75 (cancelled).
"""

import ast
import copy

import pytest
from django.conf import settings
from django.test import override_settings

from django_ask_ai.conf import ask_settings
from django_ask_ai.exceptions import AskConfigError, AskValidationError

pytestmark = [pytest.mark.security, pytest.mark.django_db]


def _ask_ai_with(**default_scope_extra):
    cfg = copy.deepcopy(settings.ASK_AI)
    cfg["SCOPES"]["default"] = {**cfg["SCOPES"]["default"], **default_scope_extra}
    return cfg


def _ask(expr, user, question):
    from django_ask_ai.testing import mock_llm
    from tests.testapp.models import Order

    with mock_llm(returns=[{"type": "queryset_expr", "value": expr}]):
        return Order.objects.ask(question, user=user)


POLICY = {"aggregate_only": ["total"]}


# -- end to end ------------------------------------------------------------------


def test_aggregate_over_large_enough_group_runs(superuser, shop_data):
    with override_settings(ASK_AI=_ask_ai_with(**POLICY)):
        result = _ask("Order.objects.aggregate(s=Sum('total'))", superuser, "total of all orders")
    assert not result.blocked, result.answer
    assert float(result.payload["s"]) == 425.0


def test_small_group_is_refused_and_audited(superuser, shop_data):
    from django_ask_ai.models import AskLog

    with override_settings(ASK_AI=_ask_ai_with(**POLICY)):
        result = _ask(
            "Order.objects.exclude(status='shipped').exclude(status='cancelled')"
            ".aggregate(s=Sum('total'))",
            superuser,
            "how much revenue did we make",
        )
    assert result.blocked
    assert "150" not in result.answer
    log = AskLog.objects.get(pk=result.audit_id)
    assert log.blocked
    assert log.error_class == "AskValidationError"
    assert "fewer than 3" in log.error_detail


def test_aggregate_filter_keyword_is_counted(shop_data):
    # the validator refuses filter= inside aggregates today; the group-size
    # check must still count it if that ever changes
    from django.db.models import Q, Sum

    from django_ask_ai.engine.group_size import enforce_min_group_size
    from tests.testapp.models import Order

    agg = Sum("total", filter=Q(status="paid"))
    with pytest.raises(AskValidationError) as exc:
        enforce_min_group_size(Order.objects.all(), [], {"s": agg}, _scope(**POLICY))
    assert exc.value.matched_pattern == "min-group-size"
    # without the filter the group is large enough
    enforce_min_group_size(Order.objects.all(), [], {"s": Sum("total")}, _scope(**POLICY))


def test_single_row_inside_arithmetic_is_refused(superuser, shop_data):
    with override_settings(ASK_AI=_ask_ai_with(**POLICY)):
        result = _ask(
            "Order.objects.filter(status='shipped').aggregate(x=Sum('total') * 2)",
            superuser,
            "twice the shipped total",
        )
    assert result.blocked
    assert "400" not in result.answer
    assert "fewer than 3" in result.answer


def test_empty_group_is_allowed(superuser, shop_data):
    with override_settings(ASK_AI=_ask_ai_with(**POLICY)):
        result = _ask(
            "Order.objects.filter(status='refunded').aggregate(s=Sum('total'))",
            superuser,
            "total of refunded orders",
        )
    assert not result.blocked, result.answer
    assert result.payload["s"] is None


def test_counting_rows_of_a_small_group_is_not_restricted(superuser, shop_data):
    # no aggregate-only field involved
    with override_settings(ASK_AI=_ask_ai_with(**POLICY)):
        result = _ask(
            "Order.objects.filter(status='paid').aggregate(n=Count('id'))",
            superuser,
            "how many paid orders",
        )
    assert not result.blocked, result.answer
    assert result.payload["n"] == 1


def test_min_group_size_one_turns_the_check_off(superuser, shop_data):
    with override_settings(ASK_AI=_ask_ai_with(min_group_size=1, **POLICY)):
        result = _ask(
            "Order.objects.filter(status='paid').aggregate(s=Sum('total'))",
            superuser,
            "total of paid orders (check off)",
        )
    assert not result.blocked, result.answer
    assert float(result.payload["s"]) == 100.0


def test_higher_minimum_refuses_whole_table(superuser, shop_data):
    with override_settings(ASK_AI=_ask_ai_with(min_group_size=5, **POLICY)):
        result = _ask(
            "Order.objects.aggregate(a=Avg('total'))", superuser, "average order total (min 5)"
        )
    assert result.blocked


# -- nested aggregates -------------------------------------------------------------


def _scope(**extra):
    from django_ask_ai.context.scopes import build_scope

    with override_settings(ASK_AI=_ask_ai_with(**extra)):
        ask_settings.validate()
        return build_scope("default")


def test_nested_aggregate_on_policy_field_is_refused():
    from django_ask_ai.engine.group_size import refuse_nested_policy_aggregates

    scope = _scope(**POLICY)
    expr = (
        "Customer.objects.filter(id__lt=Order.objects.filter(status='paid')"
        ".aggregate(s=Sum('total'))['s']).count()"
    )
    tree = ast.parse(expr, mode="eval")
    with pytest.raises(AskValidationError) as exc:
        refuse_nested_policy_aggregates(tree, None, scope)
    assert exc.value.matched_pattern == "min-group-size"


def test_terminal_aggregate_is_not_treated_as_nested():
    from django_ask_ai.engine.group_size import refuse_nested_policy_aggregates

    scope = _scope(**POLICY)
    tree = ast.parse("Order.objects.aggregate(s=Sum('total'))", mode="eval")
    refuse_nested_policy_aggregates(tree, tree.body, scope)


# -- configuration -------------------------------------------------------------------


def test_scope_default_minimum_is_three():
    assert _scope(**POLICY).min_group_size == 3


def test_scope_carries_configured_minimum():
    assert _scope(min_group_size=10, **POLICY).min_group_size == 10


def test_prompt_note_states_the_minimum():
    note = _scope(min_group_size=7, **POLICY).field_policy_note()
    assert "at least 7 values" in note


@pytest.mark.parametrize("bad", [0, -1, "3", True, 2.5])
def test_config_rejects_bad_minimum(bad):
    cfg = _ask_ai_with(min_group_size=bad, **POLICY)
    with override_settings(ASK_AI=cfg), pytest.raises(AskConfigError, match="min_group_size"):
        ask_settings.validate()
