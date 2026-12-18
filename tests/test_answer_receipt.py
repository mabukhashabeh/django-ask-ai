"""Answer receipt: what the answer actually counted, read from the query.

A text-to-SQL answer can be wrong without any error: the model picks one
reading of an ambiguous question ("orders" = paid only? this month?) and
returns a confident number. The receipt lists the model, filters, time
window, grouping, aggregation, scope and row count of the query that ran.
It is built from the validated expression with ``ast``, never from the
LLM's own explanation, so it cannot claim a filter the query does not have.
"""

from __future__ import annotations

import pytest

from django_ask_ai.engine.receipt import AnswerReceipt, build_receipt
from django_ask_ai.testing import mock_llm

pytestmark = pytest.mark.django_db


# -- builder (pure) -----------------------------------------------------------


def test_filters_and_count_are_listed():
    receipt = build_receipt('Order.objects.filter(status="paid").count()', scope="default")
    assert receipt.model == "Order"
    assert receipt.filters == ("status = 'paid'",)
    assert receipt.aggregation == ("count()",)
    assert receipt.period == ()
    assert receipt.scope == "default"


def test_exclude_is_marked_not():
    receipt = build_receipt('Order.objects.exclude(status="cancelled")', scope="s")
    assert receipt.filters == ("NOT status = 'cancelled'",)


def test_time_filters_are_called_out_as_period():
    expr = (
        "Order.objects.filter(status='paid', "
        "created_at__gte=timezone.now() - timedelta(days=30)).count()"
    )
    receipt = build_receipt(expr, scope="s")
    assert receipt.period == ("created_at >= timezone.now() - timedelta(days=30)",)
    assert "status = 'paid'" in receipt.filters
    assert len(receipt.filters) == 2


def test_date_part_lookups_are_period():
    receipt = build_receipt("Order.objects.filter(created_at__year=2026).count()", scope="s")
    assert receipt.period == ("created_at year = 2026",)


def test_grouping_aggregation_ordering_and_limit():
    expr = "Order.objects.values('status').annotate(n=Count('id'))" ".order_by('-n')[:3]"
    receipt = build_receipt(expr, scope="s")
    assert receipt.grouping == ("status",)
    assert receipt.aggregation == ("n = Count('id')",)
    assert receipt.ordering == ("-n",)
    assert receipt.limit == "first 3"


def test_q_objects_are_listed_as_written():
    expr = "Order.objects.filter(Q(status='paid') | Q(status='shipped')).count()"
    receipt = build_receipt(expr, scope="s")
    assert receipt.filters == ("Q(status='paid') | Q(status='shipped')",)


def test_distinct_is_reported():
    receipt = build_receipt("Order.objects.values('customer').distinct().count()", scope="s")
    assert "distinct" in receipt.modifiers


def test_unparseable_expression_gives_no_receipt():
    assert build_receipt("Order.objects.filter(", scope="s") is None
    assert build_receipt("", scope="s") is None


def test_to_dict_is_json_ready():
    import json

    receipt = build_receipt(
        "Order.objects.filter(status='paid').count()", scope="s", row_count=None
    )
    data = receipt.to_dict()
    json.dumps(data)
    assert data["filters"] == ["status = 'paid'"]
    assert data["row_count"] is None


# -- pipeline -------------------------------------------------------------------


def test_receipt_attached_to_generated_answer(shop_data):
    from tests.testapp.models import Order

    with mock_llm(
        returns=[
            {"type": "queryset_expr", "value": 'Order.objects.filter(status="paid").count()'},
            "1 paid order.",
        ]
    ):
        result = Order.objects.ask("how many paid orders?")
    assert isinstance(result.receipt, AnswerReceipt)
    assert result.receipt.filters == ("status = 'paid'",)
    assert result.receipt.aggregation == ("count()",)
    assert result.receipt.source == "generated"


def test_receipt_counts_rows_returned(shop_data):
    from tests.testapp.models import Order

    with mock_llm(
        returns=[
            {"type": "queryset_expr", "value": "Order.objects.filter(total__gte=75).values('id')"},
            "3 orders.",
        ]
    ):
        result = Order.objects.ask("orders of 75 or more")
    assert result.receipt.row_count == 3


def test_receipt_in_public_envelope(shop_data):
    from tests.testapp.models import Order

    with mock_llm(
        returns=[
            {"type": "queryset_expr", "value": "Order.objects.count()"},
            "4 orders.",
        ]
    ):
        result = Order.objects.ask("how many orders?")
    public = result.to_public_dict()
    assert public["receipt"]["model"] == "Order"
    assert public["receipt"]["aggregation"] == ["count()"]


def test_receipt_flags_scope_row_filter(shop_data, customer_user):
    from tests.testapp.models import Customer, Order

    alice = Customer.objects.get(name="Alice")
    alice.user = customer_user
    alice.save()
    with mock_llm(
        returns=[
            {"type": "queryset_expr", "value": "Order.objects.count()"},
            "2 orders.",
        ]
    ):
        result = Order.objects.ask("how many orders?", user=customer_user)
    assert not result.blocked
    assert result.receipt.scope == "customer"
    assert result.receipt.row_filter is True
    # the row filter itself (customer__user=...) is applied but never shown
    assert result.receipt.filters == ()
    assert "customer__user" not in str(result.to_public_dict())


def test_receipt_records_anchoring_assumption(shop_data):
    from tests.testapp.models import Order

    with mock_llm(
        returns=[
            {"type": "queryset_expr", "value": '.filter(status="paid").count()'},
            "1 paid order.",
        ]
    ):
        result = Order.objects.ask("how many paid?")
    assert any("Order" in a for a in result.receipt.assumptions)


def test_receipt_records_collapse(shop_data, settings):
    from tests.testapp.models import Order

    settings.ASK_AI = {**settings.ASK_AI, "MAX_ROWS": 2}
    from django_ask_ai.conf import ask_settings

    ask_settings.reload()
    with mock_llm(
        returns=[
            {"type": "queryset_expr", "value": "Order.objects.values('id')"},
            "4 orders.",
        ]
    ):
        result = Order.objects.ask("list orders")
    assert result.receipt.row_count == 4
    assert any("count only" in a for a in result.receipt.assumptions)


def test_blocked_answer_has_no_receipt(shop_data):
    from tests.testapp.models import Order

    with mock_llm(returns=[{"type": "queryset_expr", "value": "Order.objects.all().delete()"}]):
        result = Order.objects.ask("orders placed by alice")
    assert result.blocked
    assert result.receipt is None
    assert "receipt" not in result.to_public_dict()


def test_library_replay_receipt_names_its_source(shop_data):
    # "how many orders?" is answered from the governed metrics library, not the LLM;
    # the receipt says so.
    from tests.testapp.models import Order

    with mock_llm(returns=["4 orders."]):
        result = Order.objects.ask("how many orders?")
    assert result.library_source == "metric"
    assert result.receipt is not None
    assert result.receipt.source == "metric"


def test_prose_answer_has_no_receipt(shop_data):
    from tests.testapp.models import Order

    with mock_llm(returns=[{"type": "prose_answer", "value": "Orders are purchases."}]):
        result = Order.objects.ask("what is an order?")
    assert result.receipt is None
