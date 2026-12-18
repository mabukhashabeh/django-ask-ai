"""Governed metrics built on hidden fields or models are not advertised.

ASK_CONTEXT metrics carry a name, aliases and a description ("revenue: sum of
paid + shipped order totals"). When the caller's scope or agent profile hides
the field a metric is computed from (here ``Order.total``) or the model it
queries, running that metric is already refused by the validator. Its name
and description must not be offered either: not in clarify topics, not in the
metrics block of the LLM prompt, not in the capabilities suggestions. Metrics
over visible fields are still listed.
"""

import pytest
from django.conf import settings
from django.test import override_settings

from django_ask_ai.context.builder import build_context
from django_ask_ai.context.metric_visibility import metric_is_visible, visible_metrics
from django_ask_ai.context.scopes import resolve_scope_for_user
from django_ask_ai.engine.clarify import clarify_answer, topic_labels
from django_ask_ai.surfaces.capabilities import build_capabilities

pytestmark = [pytest.mark.security, pytest.mark.django_db]

PROFILES = {"orders-bot": {"models": ["testapp.Order"], "exclude": ["total"]}}
CONF = {**settings.ASK_AI, "AGENT_PROFILES": PROFILES}

SCOPES_NO_TOTAL = {
    **settings.ASK_AI["SCOPES"],
    "support": {**settings.ASK_AI["SCOPES"]["support"], "exclude": ["total"]},
}
CONF_NO_TOTAL = {**settings.ASK_AI, "SCOPES": SCOPES_NO_TOTAL}


def _metrics_section(built):
    """The governed-metrics block of the prompt text."""
    text = built.text
    start = text.find("governed metrics")
    assert start >= 0, "metrics block missing from the prompt"
    end = text.find("\n\n", start)
    return text[start:] if end < 0 else text[start:end]


class TestMetricIsVisible:
    def test_metric_over_excluded_field_is_hidden(self, support_user):
        with override_settings(ASK_AI=CONF):
            scope = resolve_scope_for_user(support_user, agent_profile="orders-bot")
            names = set(visible_metrics(scope))
        assert "revenue" not in names
        assert {"total_orders", "paid_order_count", "cancelled_order_count"} <= names

    def test_metric_over_hidden_model_is_hidden(self, support_user):
        meta = {"expression": "Product.objects.count()", "model": ""}
        with override_settings(ASK_AI=CONF):
            scope = resolve_scope_for_user(support_user, agent_profile="orders-bot")
            assert not metric_is_visible(meta, scope)

    def test_declared_model_wins_over_expression(self, support_user):
        meta = {"expression": "Order.objects.count()", "model": "testapp.Shipment"}
        with override_settings(ASK_AI=CONF):
            scope = resolve_scope_for_user(support_user, agent_profile="orders-bot")
            assert not metric_is_visible(meta, scope)

    def test_filter_values_are_not_mistaken_for_fields(self, support_user):
        # "total" here is a value, not a field reference
        meta = {"expression": 'Order.objects.filter(status="total").count()', "model": ""}
        with override_settings(ASK_AI=CONF):
            scope = resolve_scope_for_user(support_user, agent_profile="orders-bot")
            assert metric_is_visible(meta, scope)

    @pytest.mark.parametrize(
        "expression",
        [
            'Order.objects.aggregate(v=Sum("total"))',
            "Order.objects.filter(total__gt=10).count()",
            'Order.objects.annotate(t=F("total")).count()',
            'Order.objects.values_list("total", flat=True)',
            "Order.objects.filter(customer__orders__total__gt=0).count()",
        ],
    )
    def test_every_reference_form_counts(self, support_user, expression):
        with override_settings(ASK_AI=CONF):
            scope = resolve_scope_for_user(support_user, agent_profile="orders-bot")
            assert not metric_is_visible({"expression": expression, "model": ""}, scope)

    def test_unparseable_expression_is_hidden(self, support_user):
        with override_settings(ASK_AI=CONF):
            scope = resolve_scope_for_user(support_user, agent_profile="orders-bot")
            assert not metric_is_visible({"expression": "Order.objects.(", "model": ""}, scope)


class TestSurfaces:
    def test_clarify_topics_skip_hidden_metric(self, support_user):
        with override_settings(ASK_AI=CONF):
            scope = resolve_scope_for_user(support_user, agent_profile="orders-bot")
            topics = topic_labels(scope, limit=20)
            reply = clarify_answer("PAL", scope)
        assert "revenue" not in topics
        assert "total orders" in topics
        assert "revenue" not in reply.lower()

    def test_clarify_topics_keep_metric_without_profile(self, support_user):
        with override_settings(ASK_AI=CONF):
            scope = resolve_scope_for_user(support_user)
            assert "revenue" in topic_labels(scope, limit=20)

    def test_prompt_metrics_block_skips_hidden_metric(self, support_user):
        with override_settings(ASK_AI=CONF):
            scope = resolve_scope_for_user(support_user, agent_profile="orders-bot")
            built = build_context("how many orders?", scope)
        block = _metrics_section(built)
        assert "total_orders" in block
        assert "revenue" not in block
        assert "order totals" not in block

    def test_prompt_metrics_block_keeps_metric_without_profile(self, support_user):
        with override_settings(ASK_AI=CONF):
            scope = resolve_scope_for_user(support_user)
            built = build_context("how many orders?", scope)
        assert "revenue" in _metrics_section(built)

    def test_capabilities_suggestions_skip_hidden_metric(self, support_user):
        with override_settings(ASK_AI=CONF_NO_TOTAL):
            payload = build_capabilities(support_user)
        joined = " ".join(payload["suggestions"]).lower()
        assert "revenue" not in joined
