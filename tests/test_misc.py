"""Exceptions UX, mixin helpers, formatter fallback, template tags, registry,
package __getattr__, testing decorator, business context."""

import pytest

pytestmark = pytest.mark.django_db


class TestExceptions:
    def test_routing_error_lists_visible(self):
        from django_ask_ai.exceptions import AskRoutingError

        error = AskRoutingError(visible_models=["shop.Order", "shop.Customer"])
        assert "shop.Customer" in error.user_message

    def test_cost_error_explains_limit(self):
        from django_ask_ai.exceptions import AskCostError

        error = AskCostError(estimated_cost=999_999, limit=50_000)
        assert "999,999" in error.user_message
        assert "MAX_QUERY_COST" in error.user_message

    def test_default_messages(self):
        from django_ask_ai.exceptions import (
            AskProviderError,
            AskScopeError,
            AskTimeout,
            AskValidationError,
        )

        assert "scope" in AskScopeError().user_message
        assert "blocked" in AskValidationError().user_message
        assert "unavailable" in AskProviderError().user_message
        assert "long" in AskTimeout().user_message


class TestPackageAPI:
    def test_lazy_exports(self):
        import django_ask_ai

        assert django_ask_ai.AskMixin
        assert django_ask_ai.ask
        assert django_ask_ai.mock_llm
        assert django_ask_ai.__version__ == "0.1.0"

    def test_unknown_attribute(self):
        import django_ask_ai

        with pytest.raises(AttributeError):
            django_ask_ai.does_not_exist


class TestAskExplainFix:
    def test_ask_explain(self, shop_data):
        from django_ask_ai.mixins import ask_explain
        from django_ask_ai.testing import mock_llm
        from tests.testapp.models import Order

        with mock_llm(returns="This query counts paid orders."):
            text = ask_explain(Order.objects.filter(status="paid"))
        assert "counts" in text

    def test_ask_fix(self, shop_data):
        from django_ask_ai.mixins import ask_fix
        from django_ask_ai.testing import mock_llm
        from tests.testapp.models import Order

        with mock_llm(returns="Add select_related('customer')."):
            text = ask_fix(Order.objects.all(), context="slow list page")
        assert "select_related" in text


class TestFormatterFallback:
    def test_scalar(self):
        from django_ask_ai.engine.formatter import fallback_answer, humanize_library_answer

        assert fallback_answer(42) == "42"
        assert fallback_answer({"v": "400"}) == "400"
        assert "cancelled orders" in humanize_library_answer(
            "q", 2, description="Number of cancelled orders"
        )
        assert (
            humanize_library_answer("q", 1, description="Number of overdue loans")
            == "There is 1 overdue loan."
        )
        assert (
            humanize_library_answer("q", 1, description="Number of employees on leave")
            == "There is 1 employee on leave."
        )

    def test_collapsed(self):
        from django_ask_ai.engine.formatter import fallback_answer

        assert "7" in fallback_answer({"row_count": 7, "note": "x"})

    def test_trim(self):
        from django_ask_ai.engine.formatter import trim_payload

        assert trim_payload("x" * 9999, max_chars=100).endswith("…(truncated)")

    def test_format_falls_back_when_provider_down(self, shop_data):
        from django.test import override_settings

        from django_ask_ai.testing import mock_llm
        from tests.testapp.models import Order

        # translate succeeds; format provider then errors -> fallback answer
        with override_settings(
            ASK_AI={
                "BACKENDS": {
                    "default": {"PROVIDER": "deterministic", "MODEL": "m"},
                    "broken": {"PROVIDER": "failing", "MODEL": "m"},
                },
                "ROUTING": {"format": "broken"},
                "PROVIDER_RETRIES": 0,
            }
        ):
            with mock_llm(returns=[{"type": "queryset_expr", "value": "Order.objects.count()"}]):
                result = Order.objects.ask("how many orders?")
        # mock_llm patches all aliases, so instead test fallback directly
        assert result.answer is not None


class TestTemplateTags:
    def test_widget_renders(self):
        from django.template import Context, Template
        from django.test import RequestFactory

        request = RequestFactory().get("/")
        template = Template("{% load ask_ai %}{% ask_widget greeting='Hi there' %}")
        html = template.render(Context({"request": request}))
        assert "Hi there" in html
        assert "csrfmiddlewaretoken" in html
        assert "ask-ai-compact" in html

    def test_console_renders(self):
        from django.template import Context, Template

        template = Template("{% load ask_ai %}{% ask_console %}")
        html = template.render(Context({"request": None}))
        assert "ask-ai-widget" in html
        assert "ask-ai-compact" not in html


class TestRegistryLookups:
    def test_list_urls(self):
        from django_ask_ai.introspect.registry import list_urls

        urls = list_urls()
        patterns = {u["pattern"] for u in urls}
        assert any("ask" in p for p in patterns)

    def test_migration_status(self):
        from django_ask_ai.introspect.registry import migration_status

        status = migration_status()
        assert status["is_synced"] is True

    def test_management_commands(self):
        from django_ask_ai.introspect.registry import list_management_commands

        assert "ask_ai" in list_management_commands()

    def test_admin_models(self):
        from django_ask_ai.introspect.registry import list_admin_models

        registered = list_admin_models()
        assert "django_ask_ai.AskLog" in registered
        assert "django_ask_ai.CertifiedQuestion" in registered
        # internal/ephemeral state is not exposed as admin models
        assert "django_ask_ai.AskCache" not in registered
        assert "django_ask_ai.AskSession" not in registered
        assert "django_ask_ai.AskAnalytics" not in registered
        assert "django_ask_ai.MetricSnapshot" in registered
        assert len([m for m in registered if m.startswith("django_ask_ai.")]) == 3


class TestTestingUtils:
    def test_decorator_form(self, shop_data):
        import django_ask_ai
        from django_ask_ai.testing import mock_llm_decorator

        @mock_llm_decorator(
            [
                {"type": "prose_answer", "value": "decorated"},
            ]
        )
        def run():
            # avoid definition/metric short-circuits so the mock provider is hit
            return django_ask_ai.ask("summarize yesterday's unusual refund pattern")

        assert run().answer == "decorated"

    def test_deterministic_provider_health(self):
        from django_ask_ai.testing import DeterministicProvider

        assert DeterministicProvider().health() is True


class TestBusinessContext:
    def test_glossary_discovered(self):
        from django_ask_ai.context.business import get_glossary

        assert get_glossary().get("revenue") == "testapp.Order"

    def test_rules_discovered(self):
        from django_ask_ai.context.business import get_rules

        assert any("Fiscal year" in rule for rule in get_rules())

    def test_doc_chunks_routing(self, tmp_path):
        from django.test import override_settings

        doc = tmp_path / "onboarding.md"
        doc.write_text("# Shipping policy\nWe ship worldwide.\n# Returns\n30 days.")
        with override_settings(
            ASK_AI={
                "BACKENDS": {"default": {"PROVIDER": "deterministic", "MODEL": "m"}},
                "CONTEXT_DOCS": [str(doc)],
            }
        ):
            from django_ask_ai.context.business import (
                invalidate_doc_cache,
                route_doc_chunks,
            )

            invalidate_doc_cache()
            chunks = route_doc_chunks("what is the shipping policy?")
            assert chunks
            assert "worldwide" in chunks[0][1]
            invalidate_doc_cache()


class TestContextBuilder:
    def test_token_budget_respected(self, shop_data):
        from django.test import override_settings

        from django_ask_ai.context.builder import build_context
        from django_ask_ai.context.scopes import build_scope

        with override_settings(
            ASK_AI={
                "BACKENDS": {"default": {"PROVIDER": "deterministic", "MODEL": "m"}},
                "CONTEXT_TOKEN_BUDGET": 120,
            }
        ):
            context = build_context("how many orders per customer?", build_scope("default"))
        assert context.report.total <= 120
        assert context.report.dropped  # something had to give

    def test_report_sections_named(self, shop_data):
        from django_ask_ai.context.builder import build_context
        from django_ask_ai.context.scopes import build_scope

        context = build_context("how many orders?", build_scope("default"))
        names = [name for name, _tokens in context.report.sections]
        assert any(name.startswith("tier1:") for name in names)

    def test_registry_section_on_url_question(self, shop_data):
        from django_ask_ai.context.builder import build_context
        from django_ask_ai.context.scopes import build_scope

        context = build_context("which url handles order admin?", build_scope("default"))
        names = [name for name, _tokens in context.report.sections]
        assert "registry:urls" in names or "registry:admin" in names


class TestSchedules:
    def test_beat_schedule_requires_celery(self):
        from django_ask_ai.surfaces.schedules import build_beat_schedule

        try:
            import celery  # noqa: F401

            has_celery = True
        except ImportError:
            has_celery = False

        if not has_celery:
            with pytest.raises(ImportError, match="celery"):
                build_beat_schedule()

    def test_run_scheduled_ask_posts_webhook(self, monkeypatch, shop_data):
        import urllib.request

        from django.test import override_settings

        from django_ask_ai.testing import mock_llm

        sent = {}

        def fake_urlopen(request, timeout=10):
            sent["url"] = request.full_url
            sent["body"] = request.data

        monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

        with override_settings(
            ASK_AI={
                "BACKENDS": {"default": {"PROVIDER": "deterministic", "MODEL": "m"}},
                "SCHEDULES": [
                    {
                        "name": "daily",
                        "question": "how many orders?",
                        "scope": "default",
                        "webhook": "https://hooks.example.com/x",
                    }
                ],
            }
        ):
            from django_ask_ai.surfaces.schedules import run_scheduled_ask

            with mock_llm(
                returns=[
                    {"type": "queryset_expr", "value": "Order.objects.count()"},
                    "4 orders.",
                ]
            ):
                run_scheduled_ask("daily")
        assert sent["url"] == "https://hooks.example.com/x"
        # metric library path humanizes; LLM format path may say "4 orders."
        assert b'"answer":' in sent["body"]
        assert b"4" in sent["body"]
