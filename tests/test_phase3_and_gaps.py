"""Close documented gaps + Vision Phase 3 features."""

from __future__ import annotations

import pytest
from django.test import override_settings

from django_ask_ai.context.builder import build_context
from django_ask_ai.context.scopes import build_scope
from django_ask_ai.engine.anomaly import capture_snapshot, detect_anomalies
from django_ask_ai.engine.data_quality import data_quality_questions
from django_ask_ai.engine.drilldowns import suggest_drilldowns
from django_ask_ai.engine.library import match_metric
from django_ask_ai.engine.pipeline import Pipeline
from django_ask_ai.introspect.schema import compute_schema_hash
from django_ask_ai.models import CertifiedQuestion, MetricSnapshot

pytestmark = pytest.mark.django_db


class TestDocsGatedFromDataContext:
    def test_data_context_excludes_docs_by_default(self, tmp_path):
        doc = tmp_path / "biz.md"
        doc.write_text("# Revenue\nRevenue means paid orders.\n", encoding="utf-8")
        with override_settings(
            ASK_AI={
                "BACKENDS": {"default": {"PROVIDER": "deterministic", "MODEL": "x"}},
                "CONTEXT_DOCS": [str(doc)],
            }
        ):
            from django_ask_ai.conf import ask_settings
            from django_ask_ai.context.business import invalidate_doc_cache

            ask_settings.reload()
            invalidate_doc_cache()
            scope = build_scope("default")
            without = build_context("how many orders revenue?", scope, include_docs=False)
            with_docs = build_context("how many orders revenue?", scope, include_docs=True)
            assert not any(n.startswith("doc:") for n, _ in without.report.sections)
            assert any(n.startswith("doc:") for n, _ in with_docs.report.sections)


class TestMetricModelScope:
    def test_match_metric_respects_model(self, shop_data):
        from tests.testapp.models import Customer, Order

        assert match_metric("paid order count", model=Order) is not None
        assert match_metric("paid order count", model=Customer) is None
        assert match_metric("paid order count") is not None


class TestStructureShortCircuit:
    def test_structure_skips_llm_when_model_anchored(self, shop_data):
        from tests.testapp.models import Order

        # no mock_llm — must not call the provider
        result = Pipeline().run(
            "What do the status values mean on order?",
            model=Order,
            surface="admin",
        )
        assert not result.blocked
        assert result.intent == "structure"
        assert result.library_source == "structure"
        assert result.tokens_in == 0
        assert "paid" in (result.answer or "").lower() or "Paid" in (result.answer or "")

    def test_structure_without_model_still_routes(self, shop_data):
        from django_ask_ai.testing import mock_llm

        with mock_llm(returns={"type": "schema_lookup", "value": "testapp.Order"}):
            result = Pipeline().run("what fields does order have?")
        assert result.payload["model"] == "testapp.Order"


class TestFollowUpsAndDataQuality:
    def test_drilldowns_for_aggregate(self, shop_data):
        from tests.testapp.models import Order

        follow = suggest_drilldowns(Order, "how many orders?", 4)
        assert any("per status" in q.lower() for q in follow)

    def test_pipeline_attaches_follow_ups(self, shop_data):
        from tests.testapp.models import Order

        result = Pipeline().run("paid order count", model=Order)
        assert result.follow_ups
        assert "follow_ups" in result.to_public_dict()

    def test_data_quality_pack(self, shop_data):
        from tests.testapp.models import Order

        qs = data_quality_questions(Order)
        assert qs
        assert any("no customer" in q.lower() for q in qs)


class TestAnomalySentinel:
    def test_detect_zscore_spike(self, shop_data):
        log_expr = 'Order.objects.filter(status="paid").count()'
        cq = CertifiedQuestion.objects.create(
            question="paid order count",
            question_norm=CertifiedQuestion.normalize_question("paid order count"),
            expression=log_expr,
            scope="default",
            model_label="testapp.Order",
            schema_hash=compute_schema_hash(),
            active=True,
            watched=True,
        )
        for v in (10, 11, 9, 10, 10, 11, 10):
            MetricSnapshot.objects.create(certified_question=cq, value=v)
        MetricSnapshot.objects.create(certified_question=cq, value=80)
        alerts = detect_anomalies(z_threshold=2.5, min_samples=5, percent_threshold=0.5)
        assert alerts
        assert alerts[0].certified_id == cq.pk

    def test_capture_snapshot(self, shop_data):
        cq = CertifiedQuestion.objects.create(
            question="how many paid",
            question_norm=CertifiedQuestion.normalize_question("how many paid"),
            expression='Order.objects.filter(status="paid").count()',
            scope="default",
            model_label="testapp.Order",
            schema_hash=compute_schema_hash(),
            active=True,
            watched=True,
        )
        snap = capture_snapshot(cq)
        assert snap is not None
        assert snap.value == 1.0


class TestDecisionDualPath:
    def test_decision_metric_alias_replays_numbers(self, shop_data):
        from tests.testapp.models import Order

        result = Pipeline().run(
            "Should we prioritize revenue this week?",
            model=Order,
        )
        assert result.intent == "decision"
        assert not result.blocked
        # metric alias "revenue" replays zero-token numbers before LLM
        assert result.library_source in {"metric", "decision"}
        assert result.payload is not None
