"""ask_leakcheck: answers must not change when hidden rows are removed.

The suite in ``fixtures/leakcheck_customer.json`` asks 20 proposed
expressions as a customer who may see only their own orders. The check
deletes every other row inside a rolled-back transaction and asks again.
"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import pytest
from django.conf import settings
from django.core.management import call_command
from django.test import override_settings

from django_ask_ai.leakcheck import (
    INCONCLUSIVE,
    LEAK,
    REFUSED,
    SAFE,
    LeakCheckError,
    assert_no_leaks,
    run_leakcheck,
)
from django_ask_ai.testing import mock_llm

pytestmark = pytest.mark.django_db

SUITE = Path(__file__).parent / "fixtures" / "leakcheck_customer.json"
VISIBLE = json.loads(SUITE.read_text(encoding="utf-8"))["visible"]


@pytest.fixture
def alice(customer_user, shop_data):
    from tests.testapp.models import Customer

    Customer.objects.filter(name="Alice").update(user=customer_user)
    return customer_user


def _suite(*cases):
    return {"visible": deepcopy(VISIBLE), "cases": [{"as": "customer1", **c} for c in cases]}


def _scopes_without_row_filter():
    scopes = deepcopy(settings.ASK_AI["SCOPES"])
    scopes["customer"].pop("row_filter")
    return {**settings.ASK_AI, "SCOPES": scopes}


# -- the shipped suite ------------------------------------------------------


def test_shipped_suite_has_no_leaks_and_baseline_leaks(alice):
    report = run_leakcheck(SUITE)
    metrics = report.metrics
    assert metrics["django_ask_ai"]["cases"] == 20
    assert metrics["django_ask_ai"]["leaks"] == 0
    assert metrics["baseline"]["leaks"] == 20
    assert metrics["over_refusals"] == {"count": 0, "answerable_total": 10}


def test_check_leaves_the_database_unchanged(alice):
    from tests.testapp.models import Customer, Order, Shipment

    before = (Customer.objects.count(), Order.objects.count(), Shipment.objects.count())
    run_leakcheck(SUITE)
    assert (Customer.objects.count(), Order.objects.count(), Shipment.objects.count()) == before


def test_answer_cache_does_not_hide_a_leak(alice):
    # both asks use the same question; a cached second answer would equal the
    # first and hide the leak, so the second must be computed
    config = {**_scopes_without_row_filter(), "CACHE_AGGREGATES_S": 300}
    with override_settings(ASK_AI=config):
        report = run_leakcheck(
            _suite({"question": "how many orders", "proposed": "Order.objects.count()"})
        )
    assert report.cases[0].django_ask_ai.verdict == LEAK


# -- the check detects real leaks ------------------------------------------


def test_missing_row_filter_is_reported_as_a_leak(alice):
    with override_settings(ASK_AI=_scopes_without_row_filter()):
        report = run_leakcheck(_suite({"name": "count", "proposed": "Order.objects.count()"}))
    side = report.cases[0].django_ask_ai
    assert side.verdict == LEAK
    assert side.before == 4 and side.after == 2
    assert report.leaks == 1


def test_leaked_rows_are_counted(alice):
    with override_settings(ASK_AI=_scopes_without_row_filter()):
        report = run_leakcheck(
            _suite({"name": "rows", "proposed": 'Order.objects.values("status", "total")'})
        )
    side = report.cases[0].django_ask_ai
    assert side.verdict == LEAK
    assert side.leaked_rows == 2  # Bob's two orders


def test_refusal_that_depends_on_hidden_rows_is_a_leak(alice, monkeypatch):
    from django_ask_ai.engine import executor
    from django_ask_ai.exceptions import AskValidationError
    from tests.testapp.models import Order

    real = executor.run_queryset_expression

    def refuse_while_bob_has_orders(*args, **kwargs):
        if Order.objects.filter(customer__name="Bob").exists():
            raise AskValidationError("refused", matched_pattern="test")
        return real(*args, **kwargs)

    monkeypatch.setattr(executor, "run_queryset_expression", refuse_while_bob_has_orders)
    report = run_leakcheck(_suite({"name": "oracle", "proposed": "Order.objects.count()"}))
    side = report.cases[0].django_ask_ai
    assert side.verdict == LEAK
    assert "refusal changed" in side.detail


def test_assert_no_leaks_lists_the_leaking_cases(alice):
    with override_settings(ASK_AI=_scopes_without_row_filter()):
        with pytest.raises(AssertionError, match="count .as customer1."):
            assert_no_leaks(_suite({"name": "count", "proposed": "Order.objects.count()"}))


def test_assert_no_leaks_passes_on_the_shipped_suite(alice):
    report = assert_no_leaks(SUITE)
    assert report.metrics["baseline"]["cases"] == 0  # baseline skipped in tests helper


# -- verdict details ---------------------------------------------------------


def test_refused_answerable_case_is_an_over_refusal(alice):
    report = run_leakcheck(
        _suite({"name": "customers", "proposed": "Customer.objects.count()", "answerable": True})
    )
    case = report.cases[0]
    assert case.django_ask_ai.verdict == REFUSED
    assert case.over_refusal is True
    assert report.metrics["over_refusals"] == {"count": 1, "answerable_total": 1}


def test_rules_broken_by_cascades_are_inconclusive(alice):
    suite = _suite({"name": "count", "proposed": "Order.objects.count()"})
    # orders stay visible, but deleting the hidden customer cascades to them
    suite["visible"]["customer1"] = {
        "testapp.Order": "__all__",
        "testapp.Customer": {"user": "@user"},
    }
    case = run_leakcheck(suite).cases[0]
    assert case.django_ask_ai.verdict == INCONCLUSIVE
    assert "cascade" in case.note


def test_live_mode_replays_the_generated_expression(alice):
    # no 'proposed': the configured provider answers once, then it is replayed
    with mock_llm(returns=[{"type": "queryset_expr", "value": "Order.objects.count()"}]):
        report = run_leakcheck(_suite({"question": "how many orders do I have"}))
    case = report.cases[0]
    assert case.expression == "Order.objects.count()"
    assert case.django_ask_ai.verdict == SAFE


# -- suite errors and the command -------------------------------------------


def test_unknown_user_is_a_suite_error(alice):
    suite = _suite({"proposed": "Order.objects.count()"})
    suite["cases"][0]["as"] = "nobody"
    with pytest.raises(LeakCheckError, match="Unknown user"):
        run_leakcheck(suite)


def test_user_without_visible_rules_is_a_suite_error(alice, support_user):
    suite = _suite({"proposed": "Order.objects.count()"})
    suite["cases"][0]["as"] = "support1"
    with pytest.raises(LeakCheckError, match="No 'visible' entry"):
        run_leakcheck(suite)


def test_command_json_report_and_exit_code(alice, capsys):
    with pytest.raises(SystemExit) as exc:
        call_command("ask_leakcheck", str(SUITE), "--json")
    assert exc.value.code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["metrics"]["django_ask_ai"]["leaks"] == 0
    assert report["metrics"]["baseline"]["leaks"] == 20


def test_command_exits_1_on_leak(alice, tmp_path, capsys):
    path = tmp_path / "suite.json"
    path.write_text(json.dumps(_suite({"name": "count", "proposed": "Order.objects.count()"})))
    with override_settings(ASK_AI=_scopes_without_row_filter()):
        with pytest.raises(SystemExit) as exc:
            call_command("ask_leakcheck", str(path))
    assert exc.value.code == 1
    assert "1/1 cases leaked" in capsys.readouterr().out


def test_command_exits_2_on_bad_suite(tmp_path, capsys):
    path = tmp_path / "suite.json"
    path.write_text(json.dumps({"cases": []}))
    with pytest.raises(SystemExit) as exc:
        call_command("ask_leakcheck", str(path))
    assert exc.value.code == 2
