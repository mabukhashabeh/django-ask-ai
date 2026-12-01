"""AskLog keeps the answer receipt.

The receipt (engine/receipt.py) says which reading of a question an answer
took: model, filters, period, grouping, scope, row count. Until now it was
only returned to the caller, so an auditor looking at AskLog later could see
the generated expression but not the plain-language reading the user was
shown. These tests pin that the same receipt is stored on the AskLog row,
and that blocked answers store none.
"""

from __future__ import annotations

import json

import pytest
from django.core.management import call_command

from django_ask_ai.models import AskLog
from django_ask_ai.testing import mock_llm

pytestmark = pytest.mark.django_db


def _log(result):
    assert result.audit_id is not None
    return AskLog.objects.get(pk=result.audit_id)


def test_generated_answer_stores_its_receipt(shop_data):
    from tests.testapp.models import Order

    with mock_llm(
        returns=[
            {"type": "queryset_expr", "value": 'Order.objects.filter(status="paid").count()'},
            "1 paid order.",
        ]
    ):
        result = Order.objects.ask("how many paid orders?")
    log = _log(result)
    assert log.receipt == result.receipt.to_dict()
    assert log.receipt["filters"] == ["status = 'paid'"]
    assert log.receipt["source"] == "generated"


def test_stored_receipt_has_row_count(shop_data):
    from tests.testapp.models import Order

    with mock_llm(
        returns=[
            {"type": "queryset_expr", "value": "Order.objects.filter(total__gte=75).values('id')"},
            "3 orders.",
        ]
    ):
        result = Order.objects.ask("orders of 75 or more")
    assert _log(result).receipt["row_count"] == 3


def test_blocked_answer_stores_no_receipt(shop_data):
    from tests.testapp.models import Order

    with mock_llm(returns=[{"type": "queryset_expr", "value": "Order.objects.all().delete()"}]):
        result = Order.objects.ask("orders placed by alice")
    assert result.blocked
    assert _log(result).receipt is None


def test_prose_answer_stores_no_receipt(shop_data):
    from tests.testapp.models import Order

    with mock_llm(returns=[{"type": "prose_answer", "value": "Orders are purchases."}]):
        result = Order.objects.ask("what is an order?")
    assert _log(result).receipt is None


def test_library_replay_receipt_is_stored_with_its_source(shop_data):
    from tests.testapp.models import Order

    with mock_llm(returns=["4 orders."]):
        result = Order.objects.ask("how many orders?")
    assert result.library_source == "metric"
    assert _log(result).receipt["source"] == "metric"


def test_stored_receipt_never_contains_the_row_filter(shop_data, customer_user):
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
    log = _log(result)
    assert log.receipt["row_filter"] is True
    assert log.receipt["scope"] == "customer"
    assert "customer__user" not in json.dumps(log.receipt)


def test_receipt_is_stored_without_audit_store_prompts(shop_data, settings):
    # The receipt is metadata about the query, like generated_expression, so it
    # is kept even when prompt/response bodies are not.
    from django_ask_ai.conf import ask_settings
    from tests.testapp.models import Order

    settings.ASK_AI = {**settings.ASK_AI, "AUDIT_STORE_PROMPTS": False}
    ask_settings.reload()
    with mock_llm(
        returns=[
            {"type": "queryset_expr", "value": "Order.objects.count()"},
            "4 orders.",
        ]
    ):
        result = Order.objects.ask("count every order please")
    log = _log(result)
    assert log.response_text == ""
    assert log.receipt is not None


def test_receipt_failure_never_breaks_auditing(shop_data, monkeypatch):
    # A receipt that cannot be serialised is dropped; the AskLog row is still written.
    from django_ask_ai.engine.receipt import AnswerReceipt
    from tests.testapp.models import Order

    def boom(self):
        raise TypeError("not serialisable")

    monkeypatch.setattr(AnswerReceipt, "to_dict", boom)
    with mock_llm(
        returns=[
            {"type": "queryset_expr", "value": "Order.objects.count()"},
            "4 orders.",
        ]
    ):
        result = Order.objects.ask("how many orders in total?")
    assert result.audit_id is not None
    assert _log(result).receipt is None


def test_admin_shows_receipt_read_only():
    from django.contrib import admin

    model_admin = admin.site._registry[AskLog]
    assert "receipt" in model_admin.readonly_fields


def test_no_missing_migration():
    call_command("makemigrations", "django_ask_ai", "--check", "--dry-run", verbosity=0)
