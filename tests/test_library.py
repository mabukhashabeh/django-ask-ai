"""Certified questions, metrics, suggestions, charts, explain-record."""

from __future__ import annotations

import pytest

from django_ask_ai.engine.charts import chart_from_payload
from django_ask_ai.engine.explain_record import assemble_record_facts
from django_ask_ai.engine.library import match_metric
from django_ask_ai.engine.pipeline import Pipeline
from django_ask_ai.engine.suggestions import suggest_for_model
from django_ask_ai.introspect.schema import compute_schema_hash
from django_ask_ai.models import AskLog, CertifiedQuestion
from django_ask_ai.testing import mock_llm

pytestmark = pytest.mark.django_db


class TestMetrics:
    def test_metric_match_paid_orders(self, shop_data):
        hit = match_metric("paid order count")
        assert hit is not None
        assert hit.source == "metric"
        assert 'status="paid"' in hit.expression or "status='paid'" in hit.expression

    def test_metric_replay_zero_translate_tokens(self, shop_data):
        from tests.testapp.models import Order

        # no mock_llm — must not call the provider
        result = Pipeline().run("paid order count", model=Order, surface="code")
        assert not result.blocked
        assert result.library_source == "metric"
        assert result.payload == 1
        assert result.tokens_in == 0


class TestCertified:
    def test_certify_and_replay(self, shop_data):
        from tests.testapp.models import Order

        with mock_llm(
            returns=[
                {"type": "queryset_expr", "value": "Order.objects.count()"},
                "There are 4 orders.",
            ]
        ):
            first = Pipeline().run("how many orders total?", model=Order)
        assert first.payload == 4
        log = AskLog.objects.latest("created_at")
        cert = CertifiedQuestion.certify_from_log(log, model_label="testapp.Order")
        assert cert.question_norm

        # second ask — zero LLM tokens via certified replay
        second = Pipeline().run("how many orders total?", model=Order)
        assert second.certified
        assert second.library_source == "certified"
        assert second.payload == 4
        assert second.tokens_in == 0

    def test_drifted_certified_skipped(self, shop_data):
        from tests.testapp.models import Order

        CertifiedQuestion.objects.create(
            question="how many orders total?",
            question_norm=CertifiedQuestion.normalize_question("how many orders total?"),
            expression="Order.objects.count()",
            schema_hash="stale-hash",
            active=True,
            model_label="testapp.Order",
        )
        with mock_llm(
            returns=[
                {"type": "queryset_expr", "value": "Order.objects.count()"},
                "4",
            ]
        ):
            result = Pipeline().run("how many orders total?", model=Order)
        # stale hash must not short-circuit; falls through to LLM
        assert result.library_source != "certified" or result.certified is False
        assert compute_schema_hash() != "stale-hash"


class TestSuggestionsAndCharts:
    def test_suggestions_include_metrics(self, shop_data):
        from tests.testapp.models import Order

        suggestions = suggest_for_model(Order)
        assert suggestions
        assert any("order" in s.lower() for s in suggestions)

    def test_suggestions_are_learning_first(self, shop_data):
        from tests.testapp.models import Order

        suggestions = suggest_for_model(Order)
        # a model with ask_business leads with a plain-language definition,
        # not a count query
        assert suggestions[0].lower().startswith("what is a")

    def test_choice_field_meaning_suggested(self, shop_data):
        from tests.testapp.models import Order

        suggestions = suggest_for_model(Order)
        assert any("values mean" in s.lower() and "status" in s.lower() for s in suggestions)

    def test_metrics_scoped_to_owning_model(self, shop_data):
        from tests.testapp.models import Customer, Order

        order_sugg = " ".join(suggest_for_model(Order)).lower()
        customer_sugg = " ".join(suggest_for_model(Customer)).lower()
        # both testapp metrics query Order.objects
        assert "revenue" in order_sugg
        # ...so they must NOT appear on the Customer page
        assert "revenue" not in customer_sugg

    def test_metrics_for_model_helper(self, shop_data):
        from django_ask_ai.context.business import metrics_for_model

        assert metrics_for_model("testapp.Order", "Order")  # both metrics match
        assert metrics_for_model("testapp.Customer", "Customer") == {}

    def test_certified_questions_scoped_to_model(self, shop_data):
        from django_ask_ai.models import CertifiedQuestion

        CertifiedQuestion.objects.create(
            question="How many stuck orders are there?",
            question_norm=CertifiedQuestion.normalize_question("How many stuck orders?"),
            expression="Order.objects.count()",
            model_label="testapp.Order",
            schema_hash="x",
            active=True,
        )
        CertifiedQuestion.objects.create(
            question="Which customers are in Jordan?",
            question_norm=CertifiedQuestion.normalize_question("customers in Jordan"),
            expression="Customer.objects.count()",
            model_label="testapp.Customer",
            schema_hash="x",
            active=True,
        )
        from tests.testapp.models import Order

        order_sugg = suggest_for_model(Order)
        assert any("stuck orders" in s.lower() for s in order_sugg)
        assert not any("jordan" in s.lower() for s in order_sugg)

    def test_chart_from_groupby(self):
        chart = chart_from_payload([{"status": "paid", "n": 3}, {"status": "pending", "n": 1}])
        assert chart is not None
        assert chart["labels"] == ["paid", "pending"]
        assert chart["values"] == [3, 1]

    def test_chart_none_for_scalar(self):
        assert chart_from_payload(4) is None


class TestExplainRecord:
    def test_assemble_facts(self, shop_data):
        from tests.testapp.models import Order

        order = Order.objects.filter(status="paid").first()
        facts = assemble_record_facts(order)
        assert facts["model"] == "testapp.Order"
        assert "status" in facts["fields"]
