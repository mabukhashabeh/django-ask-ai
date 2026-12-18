"""Metadata grounding must not swallow real data queries on a choices field.

The pipeline re-routes "what statuses exist?" to the field's ``choices``
metadata when the model invents a query that only lists the options
(``values("status")`` or ``filter(status__in=[every choice])``). That
re-routing used to fire on *any* ``filter(status__in=...)`` or
``values("status")``, so data questions such as "revenue from paid and
shipped orders" or "orders per status" were answered with the list of
allowed status values instead of being executed.

shop_data has four orders: totals 100 (paid), 50 (pending), 200 (shipped),
75 (cancelled).
"""

import pytest

from django_ask_ai.engine.pipeline import _is_choices_enumeration_query

pytestmark = pytest.mark.django_db


def _ask(expr, user, question):
    from django_ask_ai.testing import mock_llm
    from tests.testapp.models import Order

    with mock_llm(returns=[{"type": "queryset_expr", "value": expr}]):
        return Order.objects.ask(question, user=user)


def _order():
    from tests.testapp.models import Order

    return Order


# -- end to end ------------------------------------------------------------------


def test_aggregate_over_status_subset_is_executed(superuser, shop_data):
    result = _ask(
        "Order.objects.filter(status__in=['paid', 'shipped']).aggregate(s=Sum('total'))",
        superuser,
        "revenue from paid and shipped orders",
    )
    assert not result.blocked, result.answer
    assert result.output_type == "queryset_expr"
    assert float(result.payload["s"]) == 300.0
    assert "Allowed values" not in result.answer


def test_count_over_status_subset_is_executed(superuser, shop_data):
    result = _ask(
        "Order.objects.filter(status__in=('paid', 'shipped')).count()",
        superuser,
        "how many orders are paid or shipped",
    )
    assert not result.blocked, result.answer
    assert result.payload == 2


def test_group_by_status_is_executed(superuser, shop_data):
    result = _ask(
        "Order.objects.values('status').annotate(n=Count('id')).order_by('status')",
        superuser,
        "how many orders per status",
    )
    assert not result.blocked, result.answer
    assert result.output_type == "queryset_expr"
    assert "Allowed values" not in result.answer
    assert {row["status"]: row["n"] for row in result.payload} == {
        "cancelled": 1,
        "paid": 1,
        "pending": 1,
        "shipped": 1,
    }


def test_listing_statuses_still_answers_from_choices(superuser, shop_data):
    result = _ask(
        "Order.objects.values('status').distinct()", superuser, "what statuses exist"
    )
    assert not result.blocked, result.answer
    assert result.output_type == "schema_lookup"
    assert "Allowed values for status" in result.answer


# -- the classifier --------------------------------------------------------------


@pytest.mark.parametrize(
    "expr",
    [
        "Order.objects.values('status')",
        "Order.objects.values('status').distinct()",
        "Order.objects.values_list('status').distinct().order_by('status')",
        "Order.objects.filter(status__in=['pending', 'paid', 'shipped', 'cancelled'])",
        (
            "Order.objects.filter(status__in=['cancelled', 'paid', 'pending', 'shipped'])"
            ".values('status')"
        ),
    ],
)
def test_enumerations_are_recognised(expr):
    assert _is_choices_enumeration_query(expr, _order())


@pytest.mark.parametrize(
    "expr",
    [
        # a subset of the choices is a condition, not a listing
        "Order.objects.filter(status__in=['paid'])",
        "Order.objects.filter(status__in=['paid', 'shipped']).aggregate(s=Sum('total'))",
        "Order.objects.filter(status__in=['paid', 'shipped']).count()",
        # every choice, but asking for a number or other columns
        "Order.objects.filter(status__in=['pending', 'paid', 'shipped', 'cancelled']).count()",
        (
            "Order.objects.filter(status__in=['pending', 'paid', 'shipped', 'cancelled'])"
            ".values('id', 'total')"
        ),
        # every choice plus another condition
        (
            "Order.objects.filter(status__in=['pending', 'paid', 'shipped', 'cancelled'],"
            " total__gt=60)"
        ),
        # grouping by the choices field is data
        "Order.objects.values('status').annotate(n=Count('id'))",
        "Order.objects.values('status').annotate(n=Count('id')).order_by('-n')",
        "Order.objects.values('status').aggregate(n=Count('id'))",
        # the values list is not a literal, so it can't be compared to the choices
        "Order.objects.filter(status__in=Order.objects.values('status'))",
        # not parseable: leave it to the validator
        "Order.objects.filter(status__in=[",
        "",
    ],
)
def test_data_queries_are_not_enumerations(expr):
    assert not _is_choices_enumeration_query(expr, _order())
