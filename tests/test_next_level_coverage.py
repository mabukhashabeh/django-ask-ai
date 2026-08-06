"""Coverage for the next-level feature modules: eval command, admin actions,
metadata renderers, business metrics/doc-chunks, charts, language, explain."""

from __future__ import annotations

import json

import pytest
from django.core.management import call_command

from django_ask_ai.testing import mock_llm

pytestmark = pytest.mark.django_db


# --------------------------------------------------------------------------- #
# manage.py ask_eval                                                          #
# --------------------------------------------------------------------------- #
class TestAskEval:
    def _suite(self, tmp_path, cases):
        p = tmp_path / "suite.json"
        p.write_text(json.dumps({"cases": cases}), encoding="utf-8")
        return str(p)

    def test_passing_suite_exit_zero(self, tmp_path, shop_data, capsys):
        suite = self._suite(
            tmp_path,
            [
                {
                    "question": "how many orders?",
                    "model": "testapp.Order",
                    "expect_type": "queryset_expr",
                    "expect_payload": 4,
                }
            ],
        )
        with mock_llm(
            returns=[
                {"type": "queryset_expr", "value": "Order.objects.count()"},
                "4 orders.",
            ]
        ):
            with pytest.raises(SystemExit) as exc:
                call_command("ask_eval", suite)
        assert exc.value.code == 0
        assert "1/1 passed" in capsys.readouterr().out

    def test_failing_case_exit_one(self, tmp_path, shop_data, capsys):
        suite = self._suite(
            tmp_path,
            [{"question": "how many orders?", "expect_payload": 999}],
        )
        with mock_llm(
            returns=[
                {"type": "queryset_expr", "value": "Order.objects.count()"},
                "4 orders.",
            ]
        ):
            with pytest.raises(SystemExit) as exc:
                call_command("ask_eval", suite)
        assert exc.value.code == 1
        assert "FAIL" in capsys.readouterr().out

    def test_expect_blocked_case(self, tmp_path, shop_data):
        suite = self._suite(
            tmp_path,
            [{"question": "delete all orders", "expect_blocked": True}],
        )
        with mock_llm(returns=[{"type": "queryset_expr", "value": "Order.objects.all().delete()"}]):
            with pytest.raises(SystemExit) as exc:
                call_command("ask_eval", suite)
        assert exc.value.code == 0

    def test_missing_question_case(self, tmp_path, shop_data):
        suite = self._suite(tmp_path, [{"model": "testapp.Order"}])
        with pytest.raises(SystemExit) as exc:
            call_command("ask_eval", suite)
        assert exc.value.code == 1

    def test_json_report(self, tmp_path, shop_data, capsys):
        suite = self._suite(tmp_path, [{"question": "how many orders?"}])
        with mock_llm(
            returns=[
                {"type": "queryset_expr", "value": "Order.objects.count()"},
                "4 orders.",
            ]
        ):
            with pytest.raises(SystemExit):
                call_command("ask_eval", suite, "--json")
        report = json.loads(capsys.readouterr().out)
        assert report["total"] == 1

    def test_load_error_exit_two(self, tmp_path, capsys):
        with pytest.raises(SystemExit) as exc:
            call_command("ask_eval", str(tmp_path / "does-not-exist.json"))
        assert exc.value.code == 2

    def test_dump_certified(self, shop_data, capsys):
        from django_ask_ai.models import CertifiedQuestion

        CertifiedQuestion.objects.create(
            question="how many orders?",
            question_norm=CertifiedQuestion.normalize_question("how many orders?"),
            expression="Order.objects.count()",
            model_label="testapp.Order",
            schema_hash="x",
            active=True,
        )
        with pytest.raises(SystemExit) as exc:
            call_command("ask_eval", "unused", "--dump-certified")
        assert exc.value.code == 0
        raw = capsys.readouterr().out
        try:
            out = json.loads(raw)
        except json.JSONDecodeError:
            import yaml

            out = yaml.safe_load(raw)
        assert out["cases"][0]["expect_expression"] == "Order.objects.count()"


# --------------------------------------------------------------------------- #
# admin actions + analytics                                                   #
# --------------------------------------------------------------------------- #
class TestAdminActions:
    def _log(self, blocked=False, output_type="queryset_expr", expr="Order.objects.count()"):
        from django_ask_ai.models import AskLog

        return AskLog.objects.create(
            scope="default",
            surface="api",
            question="how many orders?",
            question_hash=AskLog.hash_text("how many orders?"),
            output_type=output_type,
            generated_expression=expr,
            blocked=blocked,
        )

    def test_certify_selected_action(self, superuser, shop_data):
        from django.contrib.admin.sites import AdminSite

        from django_ask_ai.admin import AskLogAdmin
        from django_ask_ai.models import AskLog, CertifiedQuestion

        good = self._log()
        bad = self._log(blocked=True)
        admin_obj = AskLogAdmin(AskLog, AdminSite())

        class Req:
            user = superuser
            session = {}
            _messages = None

        req = Req()
        # message_user needs the messages framework; patch it out
        admin_obj.message_user = lambda *a, **k: None
        admin_obj.certify_selected(req, AskLog.objects.filter(pk__in=[good.pk, bad.pk]))
        assert CertifiedQuestion.objects.filter(active=True).count() == 1

    def test_deactivate_reactivate_actions(self, superuser, shop_data):
        from django.contrib.admin.sites import AdminSite

        from django_ask_ai.admin import CertifiedQuestionAdmin
        from django_ask_ai.models import CertifiedQuestion

        cq = CertifiedQuestion.objects.create(
            question="q",
            question_norm="n",
            expression="Order.objects.count()",
            model_label="testapp.Order",
            schema_hash="x",
            active=True,
        )
        admin_obj = CertifiedQuestionAdmin(CertifiedQuestion, AdminSite())
        admin_obj.deactivate(None, CertifiedQuestion.objects.all())
        cq.refresh_from_db()
        assert cq.active is False
        admin_obj.reactivate(None, CertifiedQuestion.objects.all())
        cq.refresh_from_db()
        assert cq.active is True
        assert cq.schema_hash != "x"  # refreshed to current schema

    def test_analytics_view(self, client, superuser, shop_data):
        self._log()
        self._log(blocked=True, output_type="refuse", expr="")
        client.force_login(superuser)
        response = client.get("/admin/django_ask_ai/asklog/analytics/")
        assert response.status_code == 200
        assert b"analytics" in response.content.lower()


# --------------------------------------------------------------------------- #
# metadata renderers                                                          #
# --------------------------------------------------------------------------- #
class TestMetadataRenderers:
    def test_url_facts_empty_and_full(self):
        from django_ask_ai.engine.metadata import render_url_facts

        assert "No matching" in render_url_facts([])
        out = render_url_facts([{"pattern": "/ask/", "name": "ask", "view": "v"}])
        assert "/ask/" in out

    def test_migration_facts(self):
        from django_ask_ai.engine.metadata import render_migration_facts

        assert "Pending" in render_migration_facts({"pending": ["app.0002"]})
        assert "not fully" in render_migration_facts({"applied": False})
        assert "applied" in render_migration_facts({"pending": []})
        assert render_migration_facts("raw") == "raw"

    def test_schema_focus_vs_full(self):
        from django_ask_ai.engine.metadata import render_metadata_answer

        payload = {
            "model": "testapp.Order",
            "verbose_name": "order",
            "about": "a purchase",
            "fields": [
                {
                    "name": "status",
                    "type": "CharField",
                    "verbose_name": "status",
                    "choices": [{"value": "paid", "label": "Paid"}],
                },
                {"name": "total", "type": "DecimalField"},
            ],
        }
        focused = render_metadata_answer("schema_lookup", payload, question="what statuses exist?")
        assert "paid" in focused and "Fields (" not in focused
        full = render_metadata_answer("schema_lookup", payload, question="describe the model")
        assert "Fields (" in full and "About: a purchase" in full

    def test_dispatch_url_and_migration(self):
        from django_ask_ai.engine.metadata import is_metadata_payload, render_metadata_answer

        assert is_metadata_payload("schema_lookup", {"x": 1})
        assert not is_metadata_payload("prose_answer", {"x": 1})
        assert "URLs" in render_metadata_answer("url_lookup", [{"pattern": "/x/"}])
        assert render_metadata_answer("migration_check", {"pending": []})


# --------------------------------------------------------------------------- #
# business metrics + doc chunks                                               #
# --------------------------------------------------------------------------- #
class TestBusinessContext:
    def test_get_metrics_validation(self, monkeypatch):
        from django_ask_ai.context import business

        monkeypatch.setattr(
            business,
            "_APP_CONTEXTS",
            {
                "app": {
                    "metrics": {
                        "ok": {
                            "description": "d",
                            "expression": "Order.objects.count()",
                            "aliases": "single-alias",
                        },
                        "no_expr": {"description": "x"},
                        "not_a_dict": "nope",
                    },
                    # a non-dict metrics block must be ignored
                }
            },
        )
        metrics = business.get_metrics()
        assert "ok" in metrics
        assert metrics["ok"]["aliases"] == ["single-alias"]
        assert "no_expr" not in metrics
        assert "not_a_dict" not in metrics

    def test_metrics_block_render(self, monkeypatch):
        from django_ask_ai.context import business

        monkeypatch.setattr(
            business,
            "get_metrics",
            lambda: {"m": {"description": "d", "expression": "e", "aliases": ["a"]}},
        )
        assert "governed metrics" in business.render_metrics_block()
        monkeypatch.setattr(business, "get_metrics", lambda: {})
        assert business.render_metrics_block() == ""

    def test_metrics_for_model_declared(self, monkeypatch):
        from django_ask_ai.context import business

        monkeypatch.setattr(
            business,
            "get_metrics",
            lambda: {
                "m": {
                    "description": "d",
                    "expression": "Whatever.objects.count()",
                    "aliases": ["m"],
                    "model": "testapp.Order",
                }
            },
        )
        assert "m" in business.metrics_for_model("testapp.Order", "Order")
        assert business.metrics_for_model("testapp.Customer", "Customer") == {}

    def test_doc_chunks_routing(self, tmp_path):
        from django.test import override_settings

        from django_ask_ai.context import business

        doc = tmp_path / "handbook.md"
        doc.write_text(
            "# Refunds\nRefunds are processed within 7 days.\n"
            "# Shipping\nOrders ship next day.\n",
            encoding="utf-8",
        )
        with override_settings(ASK_AI={"CONTEXT_DOCS": [str(doc)]}):
            business.invalidate_doc_cache()
            chunks = business.route_doc_chunks("what is the refund policy?")
            assert any("Refund" in h or "Refunds" in b for h, b in chunks)
            assert business.route_doc_chunks("") == []
        business.invalidate_doc_cache()


# --------------------------------------------------------------------------- #
# charts                                                                      #
# --------------------------------------------------------------------------- #
class TestCharts:
    def test_none_paths(self):
        from django_ask_ai.engine.charts import chart_from_payload

        assert chart_from_payload(5) is None
        assert chart_from_payload([]) is None
        assert chart_from_payload([1, 2]) is None  # non-dict rows
        assert chart_from_payload([{"a": 1}]) is None  # <2 keys
        assert chart_from_payload([{"a": "x", "b": "y"}]) is None  # no numeric measure
        assert chart_from_payload([{"a": i, "b": i} for i in range(60)]) is None  # too many

    def test_pie_and_bar(self):
        from django_ask_ai.engine.charts import chart_from_payload

        pie = chart_from_payload([{"status": "paid", "n": 3}, {"status": "pending", "n": 1}])
        assert pie["type"] == "pie"
        bar = chart_from_payload([{"k": str(i), "n": i} for i in range(12)])
        assert bar["type"] == "bar"


# --------------------------------------------------------------------------- #
# language edge branches                                                      #
# --------------------------------------------------------------------------- #
class TestLanguageEdges:
    def test_cjk_and_cyrillic(self):
        from django_ask_ai.engine.language import dominant_script

        assert dominant_script("注文はいくつありますか") == "cjk"
        assert dominant_script("сколько заказов") == "cyrillic"

    def test_no_script_returns_none(self):
        from django_ask_ai.engine.language import dominant_script, same_script

        assert dominant_script("12345 ??? ...") is None
        # question has no script -> any answer is acceptable
        assert same_script("12345", "any answer here")

    def test_ensure_keeps_original_when_rewrite_fails(self):
        from django_ask_ai.engine.language import ensure_answer_language

        out = ensure_answer_language(
            "كم عدد الطلبات؟",
            "There are four orders.",
            rewrite=lambda q, a: "Still English text.",  # still wrong script
        )
        assert out == "There are four orders."  # original kept


# --------------------------------------------------------------------------- #
# explain_record + suggest_overview                                           #
# --------------------------------------------------------------------------- #
class TestExplainAndOverview:
    def test_assemble_facts_includes_relations(self, shop_data):
        from django_ask_ai.engine.explain_record import assemble_record_facts
        from tests.testapp.models import Customer

        customer = Customer.objects.first()
        facts = assemble_record_facts(customer)
        assert facts["model"] == "testapp.Customer"
        # reverse relation counts (orders) are assembled deterministically
        assert "related_counts" in facts

    def test_explain_record_narrates(self, shop_data):
        from django_ask_ai.engine.explain_record import explain_record
        from tests.testapp.models import Order

        order = Order.objects.first()
        with mock_llm(returns="This order is paid."):
            answer = explain_record(order, user=None, question="explain")
        assert answer

    def test_suggest_overview_lists_metrics_and_certified(self, shop_data):
        from django_ask_ai.engine.suggestions import suggest_overview
        from django_ask_ai.introspect.schema import build_model_info
        from django_ask_ai.models import CertifiedQuestion
        from tests.testapp.models import Customer, Order

        CertifiedQuestion.objects.create(
            question="How many stuck orders?",
            question_norm="x",
            expression="Order.objects.count()",
            model_label="testapp.Order",
            schema_hash="x",
            active=True,
        )
        infos = [build_model_info(Order), build_model_info(Customer)]
        out = suggest_overview(infos, max_total=25)
        joined = " ".join(out).lower()
        assert "revenue" in joined  # global metric listed
        assert any("stuck orders" in s.lower() for s in out)  # certified listed
