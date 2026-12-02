"""ASK_AI["AUDIT_REQUIRED"]: no audit row, no answer.

By default an AskLog write that fails is swallowed so that auditing never
breaks answering. Projects that must account for every read (compliance,
regulated data) can turn on AUDIT_REQUIRED. Then:

* before any data is read, the pipeline checks that AskLog is reachable;
  if not, the question is refused and no query runs;
* after answering, if the AskLog row could not be written, the answer is
  withheld: no text, rows, queryset, chart or receipt reach the caller.
"""

from __future__ import annotations

from unittest import mock

import pytest
from django.db import DatabaseError
from django.test import override_settings

from django_ask_ai.conf import ask_settings
from django_ask_ai.exceptions import AskConfigError
from django_ask_ai.testing import mock_llm
from tests.settings import ASK_AI as BASE

pytestmark = pytest.mark.django_db


def _settings(**extra):
    return override_settings(ASK_AI={**BASE, **extra})


def _ask_paid_count():
    from tests.testapp.models import Order

    with mock_llm(
        returns=[
            {"type": "queryset_expr", "value": 'Order.objects.filter(status="paid").count()'},
            "1 paid order.",
        ]
    ):
        return Order.objects.ask("how many paid orders?")


def test_default_is_off_and_answering_survives_a_failed_audit_write(shop_data):
    # Unchanged behaviour: a broken audit write does not cost the answer.
    with mock.patch(
        "django_ask_ai.models.AskLog.objects.create", side_effect=DatabaseError("down")
    ):
        result = _ask_paid_count()
    assert not result.blocked
    assert result.audit_id is None
    assert result.answer


def test_required_audit_writes_the_row_as_usual(shop_data):
    with _settings(AUDIT_REQUIRED=True):
        result = _ask_paid_count()
    assert not result.blocked
    assert result.audit_id is not None


def test_required_audit_withholds_the_answer_when_the_row_cannot_be_written(shop_data):
    with (
        _settings(AUDIT_REQUIRED=True),
        mock.patch("django_ask_ai.models.AskLog.objects.create", side_effect=DatabaseError("down")),
    ):
        result = _ask_paid_count()
    assert result.blocked
    assert result.blocked_stage == "audit"
    assert result.audit_id is None
    assert result.payload is None
    assert result.queryset is None
    assert result.chart is None
    assert result.receipt is None
    assert "1" not in (result.answer or "")
    public = result.to_public_dict()
    assert public["blocked"] is True
    assert "receipt" not in public


def test_required_audit_withholds_a_returned_queryset(shop_data):
    from tests.testapp.models import Order

    with (
        _settings(AUDIT_REQUIRED=True),
        mock.patch("django_ask_ai.models.AskLog.objects.create", side_effect=DatabaseError("down")),
        mock_llm(returns=[{"type": "queryset_expr", "value": "Order.objects.all()"}]),
    ):
        result = Order.objects.ask("all orders", return_qs=True)
    assert result.blocked
    assert result.queryset is None


def test_unreachable_audit_table_refuses_before_any_query_runs(shop_data):
    from django_ask_ai.engine import pipeline

    with (
        _settings(AUDIT_REQUIRED=True),
        mock.patch(
            "django_ask_ai.models.AskLog.objects.exists", side_effect=DatabaseError("no table")
        ),
        mock.patch.object(pipeline.Pipeline, "_execute") as execute,
        mock.patch.object(pipeline.Pipeline, "_replay_library") as replay,
    ):
        result = _ask_paid_count()
    assert result.blocked
    assert result.blocked_stage == "audit"
    execute.assert_not_called()
    replay.assert_not_called()
    assert result.payload is None


def test_audit_required_with_audit_off_is_a_config_error():
    with _settings(AUDIT=False, AUDIT_REQUIRED=True), pytest.raises(AskConfigError, match="needs"):
        ask_settings.validate()


def test_audit_required_must_be_a_bool():
    with _settings(AUDIT_REQUIRED="yes"), pytest.raises(AskConfigError, match="True or False"):
        ask_settings.validate()
