"""Guardrails: cost gating, serialization, collapse, cache, timeouts."""

import datetime
import decimal

import pytest
from django.test import override_settings

from django_ask_ai.engine import guardrails
from django_ask_ai.engine.guardrails import (
    _serialize_value,
    cache_get,
    cache_key,
    cache_set,
    estimate_query_cost,
    execute_queryset,
    gate_cost,
    statement_timeout,
)
from django_ask_ai.exceptions import AskCostError

pytestmark = pytest.mark.django_db


class TestSerialization:
    def test_decimal(self):
        assert _serialize_value(decimal.Decimal("1.50")) == "1.50"

    def test_datetime(self):
        value = datetime.datetime(2026, 1, 1, 12, 0)
        assert _serialize_value(value) == "2026-01-01T12:00:00"

    def test_nested(self):
        data = {"a": [decimal.Decimal("2"), datetime.date(2026, 1, 1)], "b": None}
        assert _serialize_value(data) == {"a": ["2", "2026-01-01"], "b": None}

    def test_unknown_type_stringified(self):
        class Weird:
            def __str__(self):
                return "weird"

        assert _serialize_value(Weird()) == "weird"


class TestCostGate:
    def test_sqlite_has_no_gate(self, shop_data):
        from django.db import connection

        from tests.testapp.models import Order

        if connection.vendor != "sqlite":
            pytest.skip("SQLite-only: other backends do estimate query cost")

        assert estimate_query_cost(Order.objects.all()) is None
        assert gate_cost(Order.objects.all()) is None

    def test_gate_raises_when_over_limit(self, monkeypatch, shop_data):
        from tests.testapp.models import Order

        monkeypatch.setattr(guardrails, "estimate_query_cost", lambda qs: 1_000_000.0)
        with pytest.raises(AskCostError) as excinfo:
            gate_cost(Order.objects.all())
        assert "raise" in excinfo.value.user_message
        assert excinfo.value.estimated_cost == 1_000_000.0


class TestExecute:
    def test_scalar(self, shop_data):
        from tests.testapp.models import Order

        result = execute_queryset(Order.objects.count(), excluded_fields=set())
        assert result.kind == "scalar"
        assert result.payload == 4

    def test_rows_strip_excluded(self, shop_data):
        from tests.testapp.models import Order

        result = execute_queryset(
            Order.objects.values("status", "total", "internal_margin"),
            excluded_fields={"internal_margin"},
        )
        assert result.kind == "rows"
        assert all("internal_margin" not in row for row in result.payload)

    def test_instances_strip_excluded(self, shop_data):
        from tests.testapp.models import Order

        result = execute_queryset(Order.objects.all(), excluded_fields={"internal_margin"})
        assert all("internal_margin" not in row for row in result.payload)

    def test_single_instance(self, shop_data):
        from tests.testapp.models import Order

        order = Order.objects.first()
        result = execute_queryset(order, excluded_fields={"internal_margin"})
        assert result.row_count == 1
        assert "internal_margin" not in result.payload

    @override_settings(
        ASK_AI={
            "BACKENDS": {"default": {"PROVIDER": "deterministic", "MODEL": "m"}},
            "MAX_ROWS": 2,
        }
    )
    def test_collapse(self, shop_data):
        from tests.testapp.models import Order

        result = execute_queryset(Order.objects.all(), excluded_fields=set())
        assert result.kind == "collapsed_count"
        assert result.row_count == 4


class TestStatementTimeout:
    def test_noop_on_sqlite(self, shop_data):
        from tests.testapp.models import Order

        with statement_timeout():
            assert Order.objects.count() == 4


class TestCache:
    def test_key_stability_and_normalization(self):
        schema_hash = "abc"
        assert cache_key("s", "How  Many ORDERS?", schema_hash) == cache_key(
            "s", "how many orders?", schema_hash
        )
        assert cache_key("s", "q", "abc") != cache_key("s", "q", "xyz")
        assert cache_key("a", "q", "h") != cache_key("b", "q", "h")

    @override_settings(
        ASK_AI={
            "BACKENDS": {"default": {"PROVIDER": "deterministic", "MODEL": "m"}},
            "CACHE_AGGREGATES_S": 300,
        }
    )
    def test_set_and_get(self):
        cache_set("k1" * 32, {"answer": "42"}, "hash")
        assert cache_get("k1" * 32) == {"answer": "42"}

    def test_disabled_when_ttl_zero(self):
        cache_set("k2" * 32, {"answer": "42"}, "hash")
        assert cache_get("k2" * 32) is None

    @override_settings(
        ASK_AI={
            "BACKENDS": {"default": {"PROVIDER": "deterministic", "MODEL": "m"}},
            "CACHE_AGGREGATES_S": 300,
        }
    )
    def test_non_json_payload_skipped(self):
        cache_set("k3" * 32, {"x": object()}, "hash")
        assert cache_get("k3" * 32) is None
