"""OOB ship items: capabilities admin helper, explain prose, charts in public dict."""

from __future__ import annotations

import pytest
from django.urls import reverse

from django_ask_ai.engine.charts import chart_from_payload
from django_ask_ai.engine.explain_record import (
    _facts_to_prose,
    assemble_record_facts,
    explain_record,
)
from django_ask_ai.surfaces.capabilities import build_capabilities

pytestmark = pytest.mark.django_db


class TestCapabilities:
    def test_build_capabilities(self, shop_data, superuser):
        caps = build_capabilities(superuser)
        assert caps["scope"]
        assert isinstance(caps["topics"], list)
        assert isinstance(caps["suggestions"], list)

    def test_admin_capabilities_view(self, client, shop_data, superuser):
        client.force_login(superuser)
        url = reverse("admin:django_ask_ai_asklog_capabilities")
        resp = client.get(url)
        assert resp.status_code == 200
        assert b"Visible models" in resp.content


class TestExplainRecord:
    def test_facts_to_prose(self, shop_data):
        from tests.testapp.models import Order

        order = Order.objects.filter(status="paid").first()
        facts = assemble_record_facts(order)
        text = _facts_to_prose(facts)
        assert "status" in text.lower() or str(order.pk) in text

    def test_explain_never_empty(self, shop_data):
        from django_ask_ai.testing import mock_llm
        from tests.testapp.models import Order

        order = Order.objects.first()
        with mock_llm(returns=["{not json"]):
            text = explain_record(order)
        assert text.strip()
        assert "{" not in text or "status" in text.lower()


class TestChartEnvelope:
    def test_chart_from_breakdown(self):
        chart = chart_from_payload([{"status": "paid", "n": 3}, {"status": "pending", "n": 1}])
        assert chart is not None
        assert chart["labels"] == ["paid", "pending"]
        assert chart["values"] == [3, 1]
