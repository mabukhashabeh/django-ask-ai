"""Solid fixes: definitions, breakdowns, metric literal match, empty-cache guard."""

from __future__ import annotations

import pytest

from django_ask_ai.engine.definitions import (
    answer_definition,
    breakdown_expression,
    is_breakdown_question,
    is_definition_question,
    structure_question,
)
from django_ask_ai.engine.library import match_metric
from django_ask_ai.engine.pipeline import Pipeline
from django_ask_ai.testing import mock_llm

pytestmark = pytest.mark.django_db


class TestDefinitionAndMetricGuards:
    def test_what_is_not_a_count_metric(self, shop_data):
        # stemming must NOT let "how many companies"-style aliases match this
        assert match_metric("What is a company?") is None
        assert match_metric("What is a order?") is None
        assert is_definition_question("What is a company?")

    def test_literal_metric_still_matches(self, shop_data):
        hit = match_metric("what is revenue?")
        assert hit is not None
        assert hit.source == "metric"
        assert match_metric("paid order count") is not None

    def test_definition_uses_ask_business(self, shop_data):
        from tests.testapp.models import Order

        text = answer_definition("What is an order?", model=Order)
        assert text
        assert "stuck" in text.lower() or "order" in text.lower()

    def test_unknown_short_term_misses_even_with_model(self, shop_data):
        from tests.testapp.models import Order

        text = answer_definition("what is ppl?", model=Order)
        assert text
        assert "not in this project" in text.lower() or "glossary" in text.lower()
        # Must not dump Order.ask_business as if it defined "ppl"
        assert not text.lower().startswith("order:")


class TestBreakdown:
    def test_per_status_expression(self, shop_data):
        from tests.testapp.models import Order

        expr = breakdown_expression("How many order per status?", Order)
        assert breakdown_expression("orders by status", Order) is not None
        assert is_breakdown_question("orders by status")
        assert expr is not None
        assert 'values("status")' in expr
        assert "Count(" in expr

    def test_breakdown_runs_without_llm(self, shop_data):
        from tests.testapp.models import Order

        with mock_llm(returns=["should not be called"]):
            result = Pipeline().run(
                "How many order per status?",
                model=Order,
                surface="admin",
            )
        assert not result.blocked
        assert result.library_source == "breakdown"
        assert isinstance(result.payload, list)
        assert result.answer and result.answer.strip()


class TestEmptyCacheGuard:
    def test_blank_answer_not_cached(self, shop_data):
        from django_ask_ai.engine import guardrails

        guardrails.cache_set(
            "k",
            {"answer": "", "output_type": "queryset_expr", "payload": None},
            "hash",
        )
        assert guardrails.cache_get("k") is None

    def test_real_answer_cached(self, shop_data):
        from django.test import override_settings

        from django_ask_ai.engine import guardrails

        with override_settings(
            ASK_AI={
                "BACKENDS": {"default": {"PROVIDER": "deterministic", "MODEL": "m"}},
                "CACHE_AGGREGATES_S": 300,
            }
        ):
            from django_ask_ai.conf import ask_settings

            ask_settings.reload()
            guardrails.cache_set(
                "k2",
                {"answer": "4", "output_type": "queryset_expr", "payload": 4},
                "hash",
            )
            assert guardrails.cache_get("k2")["answer"] == "4"


class TestStructureGrounding:
    def test_structure_detect(self):
        assert structure_question("What do the status values mean on order?")
        assert not structure_question("what is the promissory note")
