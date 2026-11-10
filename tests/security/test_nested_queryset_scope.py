"""Nested querysets in filter arguments must obey the scope row filter.

``Order.objects.filter(customer__in=Order.objects.filter(...).values("customer"))``
compiles to a subquery. The executor only wrapped the outer queryset with the
row filter, so the inner one read every row: whether the outer query returned
anything depended on rows the user cannot see (a boolean oracle). Every
``Model.objects`` in the expression is now evaluated under the row filter.
"""

import pytest
from django.db.models import Q

from django_ask_ai.context.scopes import ResolvedScope
from django_ask_ai.engine.executor import run_queryset_expression
from django_ask_ai.engine.validator import QuerysetValidator

pytestmark = [pytest.mark.security, pytest.mark.django_db]

PATHS = {"status", "total", "created_at", "customer", "customer__country"}


@pytest.fixture
def validator():
    from tests.testapp.models import Order

    return QuerysetValidator({"Order": Order}, PATHS)


def _paid_only():
    # the user may see paid orders only (Alice's single paid order)
    return ResolvedScope(name="t", schema="__all__", row_filter=lambda user: Q(status="paid"))


def _run(expr, validator, scope):
    result, _qs, _expr = run_queryset_expression(
        expr, validator, user=None, scope=scope, excluded_fields=set()
    )
    return result.payload


def test_scalar_subquery_answer_does_not_depend_on_hidden_rows(validator, shop_data):
    from tests.testapp.models import Order

    expr = (
        'Order.objects.filter(total__lte=Order.objects.filter(status="shipped")'
        '.values("total")[:1]).count()'
    )
    before = _run(expr, validator, _paid_only())
    Order.objects.filter(status="shipped").delete()  # a row the user cannot see
    after = _run(expr, validator, _paid_only())
    assert before == after == 0


def test_in_lookup_subquery_is_row_filtered(validator, shop_data):
    # the pending order is hidden; it must not decide whether Alice's paid order counts
    expr = (
        'Order.objects.filter(customer__in=Order.objects.filter(status="pending")'
        '.values("customer")).count()'
    )
    assert _run(expr, validator, _paid_only()) == 0


def test_exclude_subquery_is_row_filtered(validator, shop_data):
    expr = (
        'Order.objects.exclude(customer__in=Order.objects.filter(status="pending")'
        '.values("customer")).count()'
    )
    assert _run(expr, validator, _paid_only()) == 1


def test_subquery_inside_q_is_row_filtered(validator, shop_data):
    expr = (
        'Order.objects.filter(Q(customer__in=Order.objects.filter(status="pending")'
        '.values("customer"))).count()'
    )
    assert _run(expr, validator, _paid_only()) == 0


def test_doubly_nested_subquery_is_row_filtered(validator, shop_data):
    expr = (
        "Order.objects.filter(customer__in=Order.objects.filter("
        'pk__in=Order.objects.filter(status="pending")).values("customer")).count()'
    )
    assert _run(expr, validator, _paid_only()) == 0


def test_row_filter_returning_none_empties_nested_querysets(validator, shop_data):
    scope = ResolvedScope(name="t", schema="__all__", row_filter=lambda user: None)
    expr = (
        'Order.objects.filter(customer__in=Order.objects.filter(status="pending")'
        '.values("customer")).count()'
    )
    assert _run(expr, validator, scope) == 0


def test_unfiltered_scope_keeps_nested_querysets(validator, shop_data):
    scope = ResolvedScope(name="t", schema="__all__")
    expr = (
        'Order.objects.filter(customer__in=Order.objects.filter(status="pending")'
        '.values("customer")).count()'
    )
    assert _run(expr, validator, scope) == 2  # Alice's two orders
