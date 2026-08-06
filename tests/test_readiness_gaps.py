"""Coverage + UX readiness gaps found in live dogfood rounds."""

from __future__ import annotations

import pytest
from django.core.management import call_command

from django_ask_ai.exceptions import AskOutputError
from django_ask_ai.introspect import semantic
from django_ask_ai.introspect.schema import build_model_info, build_tier0_index

pytestmark = pytest.mark.django_db


class TestOutputErrorUX:
    def test_user_message_hides_parse_diagnostics(self):
        exc = AskOutputError("Model output did not contain a JSON object.", raw="{nope")
        assert "JSON object" not in exc.user_message
        assert "rephrase" in exc.user_message.lower()


class TestSemanticRouter:
    def test_catalog_helpers(self, shop_data):
        index = build_tier0_index()
        catalog = semantic._catalog(index)
        assert "testapp.Order" in catalog
        assert semantic._should_use_ai("lexical", 200, 50) is False
        assert semantic._should_use_ai("auto", 5, 50) is False
        assert semantic._should_use_ai("ai", 5, 50) is False  # deterministic backend
        assert semantic._parse_labels('{"models":["testapp.Order"]}') == ["testapp.Order"]
        assert semantic._parse_labels("not json") == []

    def test_select_models_small_schema_returns_all(self, shop_data):
        from tests.testapp.models import Order

        visible = [build_model_info(Order)]
        picked = semantic.select_models(
            "how many paid orders",
            visible,
            scope_name="default",
            max_models=6,
        )
        assert picked == visible

    def test_select_models_lexical_fallback_on_large_index(self, shop_data):
        index = build_tier0_index()
        # Force the "large schema" branch with max_models=1
        picked = semantic.select_models(
            "how many paid orders",
            index,
            scope_name="default",
            max_models=1,
        )
        assert len(picked) <= 1
        assert picked

    def test_route_cache_roundtrip(self, shop_data):
        key = semantic._route_cache_key("default", "how many orders", "hash1")
        semantic._cache_set(key, ["testapp.Order"], "hash1")
        assert semantic._cache_get(key) == ["testapp.Order"]


class TestAskWatchCommand:
    def test_ask_watch_capture_only(self, shop_data, capsys):
        call_command("ask_watch", "--capture-only")
        out = capsys.readouterr().out
        assert "captured" in out.lower()

    def test_ask_watch_detect_none(self, shop_data, capsys):
        call_command("ask_watch", "--detect-only")
        out = capsys.readouterr().out
        assert "anomalies" in out.lower()


class TestSchedulesAndSemanticAI:
    def test_run_scheduled_ask_without_webhook(self, shop_data):
        from django.test import override_settings

        from django_ask_ai.conf import ask_settings
        from django_ask_ai.surfaces.schedules import run_scheduled_ask

        with override_settings(
            ASK_AI={
                "BACKENDS": {"default": {"PROVIDER": "deterministic", "MODEL": "m"}},
                "SCHEDULES": [
                    {
                        "name": "daily",
                        "question": "paid order count",
                        "scope": "default",
                    }
                ],
            }
        ):
            ask_settings.reload()
            run_scheduled_ask("daily")
            run_scheduled_ask("missing")  # no-op

    def test_run_anomaly_watch_no_alerts(self, shop_data):
        from django_ask_ai.surfaces.schedules import run_anomaly_watch

        run_anomaly_watch("anomaly-watch")

    def test_ai_route_uses_mock_provider(self, shop_data):
        from django_ask_ai.introspect.schema import build_tier0_index
        from django_ask_ai.testing import mock_llm

        index = build_tier0_index()
        with mock_llm(returns=['{"models": ["testapp.Order"]}']):
            picked = semantic._ai_route(
                "how many paid orders",
                index,
                "default",
                max_models=3,
            )
        assert picked
        assert any(p.label == "testapp.Order" for p in picked)


class TestPipelineOutputErrorFriendly:
    def test_unparseable_model_output_is_friendly(self, shop_data):
        from django_ask_ai.engine.pipeline import Pipeline
        from django_ask_ai.testing import mock_llm
        from tests.testapp.models import Order

        with mock_llm(returns=["sorry I cannot make JSON today", "still not json"]):
            result = Pipeline().run(
                "how many weird unpaid zebra orders this quarter?",
                model=Order,
                surface="test",
            )
        assert result.blocked or result.answer
        text = result.answer or ""
        assert "JSON object" not in text
        if result.blocked:
            assert (
                "rephrase" in text.lower() or "safe" in text.lower() or "try again" in text.lower()
            )
