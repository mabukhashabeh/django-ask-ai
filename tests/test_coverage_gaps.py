"""Edge-case suite: scope internals, DB-specific guardrails, REPL loop,
bedrock, schedules edge paths, base provider HTTP success."""

import io
import json
import sys
import types

import pytest
from django.db.models import Q
from django.test import override_settings

from django_ask_ai.exceptions import AskConfigError, AskScopeError

pytestmark = pytest.mark.django_db

BASE = {"BACKENDS": {"default": {"PROVIDER": "deterministic", "MODEL": "m"}}}


class TestScopeInternals:
    def test_app_label_schema_entry(self):
        from django_ask_ai.context.scopes import ResolvedScope

        scope = ResolvedScope(name="x", schema=["testapp"])
        labels = {i.label for i in scope.visible_index()}
        assert "testapp.Order" in labels
        assert "testapp.Payroll" in labels

    def test_row_filter_with_q_object(self, shop_data):
        from django_ask_ai.context.scopes import ResolvedScope
        from tests.testapp.models import Order

        scope = ResolvedScope(name="x", schema="__all__", row_filter=lambda user: Q(status="paid"))
        assert scope.apply_row_filter(Order.objects.all(), None).count() == 1

    def test_row_filter_bad_return_type(self, shop_data):
        from django_ask_ai.context.scopes import ResolvedScope
        from tests.testapp.models import Order

        scope = ResolvedScope(name="x", schema="__all__", row_filter=lambda user: 42)
        with pytest.raises(AskConfigError):
            scope.apply_row_filter(Order.objects.all(), None)

    def test_load_row_filter_bad_dotted_path(self):
        from django_ask_ai.context.scopes import _load_row_filter

        with pytest.raises(AskConfigError, match="could not be imported"):
            _load_row_filter("nowhere.nothing.callable", "x")

    def test_load_row_filter_not_callable(self):
        from django_ask_ai.context.scopes import _load_row_filter

        with pytest.raises(AskConfigError, match="not callable"):
            _load_row_filter("tests.testapp.models", "x")

    def test_anonymous_user_denied(self):
        from django.contrib.auth.models import AnonymousUser

        from django_ask_ai.context.scopes import resolve_scope_for_user

        with pytest.raises(AskScopeError, match="signed in"):
            resolve_scope_for_user(AnonymousUser())

    def test_exclude_noop_when_no_matching_fields(self):
        from django_ask_ai.context.scopes import ResolvedScope

        scope = ResolvedScope(name="x", schema="__all__", exclude_paths={"nonexistent"})
        order = next(i for i in scope.visible_index() if i.label == "testapp.Order")
        assert "status" in {f.name for f in order.fields}


class FakeCursor:
    def __init__(self, rows):
        self.rows = rows
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))

    def fetchone(self):
        return self.rows[0]

    def fetchall(self):
        return self.rows

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class TestGuardrailsDBBranches:
    def _fake_connection(self, vendor, cursor):
        connection = types.SimpleNamespace(vendor=vendor, cursor=lambda: cursor)
        return connection

    def test_postgres_explain_cost(self, monkeypatch, shop_data):
        from django_ask_ai.engine import guardrails
        from tests.testapp.models import Order

        plan = [([{"Plan": {"Total Cost": 1234.5}}],)]
        cursor = FakeCursor(plan)
        monkeypatch.setattr(
            guardrails, "_connection", lambda: self._fake_connection("postgresql", cursor)
        )
        assert guardrails.estimate_query_cost(Order.objects.all()) == 1234.5
        assert cursor.executed[0][0].startswith("EXPLAIN (FORMAT JSON)")

    def test_postgres_explain_string_payload(self, monkeypatch, shop_data):
        from django_ask_ai.engine import guardrails
        from tests.testapp.models import Order

        plan = [(json.dumps([{"Plan": {"Total Cost": 42.0}}]),)]
        cursor = FakeCursor(plan)
        monkeypatch.setattr(
            guardrails, "_connection", lambda: self._fake_connection("postgresql", cursor)
        )
        assert guardrails.estimate_query_cost(Order.objects.all()) == 42.0

    def test_mysql_row_estimate(self, monkeypatch, shop_data):
        from django_ask_ai.engine import guardrails
        from tests.testapp.models import Order

        rows = [(1, "SIMPLE", "t", None, "ALL", None, None, None, None, 5000, None, None)]
        cursor = FakeCursor(rows)
        monkeypatch.setattr(
            guardrails, "_connection", lambda: self._fake_connection("mysql", cursor)
        )
        assert guardrails.estimate_query_cost(Order.objects.all()) == 5000.0

    def test_mysql_statement_timeout_set_and_reset(self, monkeypatch, shop_data):
        from django_ask_ai.engine import guardrails

        cursor = FakeCursor([(0,)])
        monkeypatch.setattr(
            guardrails, "_connection", lambda: self._fake_connection("mysql", cursor)
        )
        with guardrails.statement_timeout():
            pass
        statements = [sql for sql, _params in cursor.executed]
        assert any("max_execution_time" in sql for sql in statements)
        assert statements[-1].endswith("= 0") or "= 0" in statements[-1]

    def test_non_sql_queryset_returns_none(self, monkeypatch, shop_data):
        from django_ask_ai.engine import guardrails

        class NotAQuery:
            class query:
                @staticmethod
                def sql_with_params():
                    raise ValueError("no sql")

        assert guardrails.estimate_query_cost(NotAQuery()) is None


class TestREPL:
    def _run_repl(self, monkeypatch, inputs, ask_result=None):
        from django_ask_ai.management.commands.ask_ai import Command

        command = Command()
        outputs = []
        command.stdout.write = lambda text, *a, **k: outputs.append(str(text))

        lines = iter(inputs)

        def fake_input(prompt=""):
            try:
                return next(lines)
            except StopIteration:
                raise EOFError

        monkeypatch.setattr("builtins.input", fake_input)
        if ask_result is not None:
            monkeypatch.setattr(command, "_ask", lambda q, o: ask_result)
        command._repl({"scope": None, "show_qs": False})
        return "\n".join(outputs)

    def test_repl_help_models_scope_toggle_exit(self, monkeypatch, shop_data):
        out = self._run_repl(
            monkeypatch, ["help", "models", "scope support", "--show-qs", "", "exit"]
        )
        assert "commands:" in out
        assert "testapp.Order" in out
        assert "scope set to 'support'" in out
        assert "show-qs on" in out

    def test_repl_question_flow(self, monkeypatch, shop_data):
        from django_ask_ai.engine.pipeline import AskResult

        result = AskResult(answer="42 orders.", generated_expression="Order.objects.count()")
        out = self._run_repl(monkeypatch, ["how many orders?", "quit"], ask_result=result)
        assert "42 orders." in out

    def test_repl_blocked_answer(self, monkeypatch, shop_data):
        from django_ask_ai.engine.pipeline import AskResult

        result = AskResult(answer="Not allowed.", blocked=True)
        out = self._run_repl(monkeypatch, ["delete all", "exit"], ask_result=result)
        assert "Not allowed." in out

    def test_provider_failure_exit_code(self, shop_data):
        from django.core.management import call_command

        with override_settings(
            ASK_AI={
                "BACKENDS": {"default": {"PROVIDER": "failing", "MODEL": "m"}},
                "PROVIDER_RETRIES": 0,
            }
        ):
            import tests.test_providers  # noqa: F401 - registers FailingProvider

            with pytest.raises(SystemExit) as excinfo:
                # must not hit a zero-token metric — needs the failing provider
                call_command("ask_ai", "how many order rows exist right now?")
        assert excinfo.value.code == 4


class TestBedrock:
    def test_converse_parsing_with_fake_boto3(self, monkeypatch):
        from django_ask_ai.providers.bedrock import BedrockProvider

        class FakeClient:
            def converse(self, **kwargs):
                return {
                    "output": {"message": {"content": [{"text": "bedrock says hi"}]}},
                    "usage": {"inputTokens": 5, "outputTokens": 2},
                }

        fake_boto3 = types.ModuleType("boto3")
        fake_boto3.client = lambda *a, **k: FakeClient()
        fake_botocore_config = types.ModuleType("botocore.config")
        fake_botocore_config.Config = lambda **k: None
        fake_botocore_exceptions = types.ModuleType("botocore.exceptions")

        class BotoCoreError(Exception):
            pass

        class ClientError(Exception):
            pass

        fake_botocore_exceptions.BotoCoreError = BotoCoreError
        fake_botocore_exceptions.ClientError = ClientError
        fake_botocore = types.ModuleType("botocore")
        fake_botocore.config = fake_botocore_config
        fake_botocore.exceptions = fake_botocore_exceptions

        monkeypatch.setitem(sys.modules, "boto3", fake_boto3)
        monkeypatch.setitem(sys.modules, "botocore", fake_botocore)
        monkeypatch.setitem(sys.modules, "botocore.config", fake_botocore_config)
        monkeypatch.setitem(sys.modules, "botocore.exceptions", fake_botocore_exceptions)

        provider = BedrockProvider(model="anthropic.claude", options={"region": "eu-west-1"})
        response = provider.complete(system="s", user="u")
        assert response.text == "bedrock says hi"
        assert response.tokens_in == 5


class TestSchedulesEdges:
    def test_unknown_schedule_name_noop(self):
        from django_ask_ai.surfaces.schedules import run_scheduled_ask

        run_scheduled_ask("ghost")  # no error, no webhook

    @override_settings(
        ASK_AI={
            **BASE,
            "SCHEDULES": [{"name": "no-hook", "question": "how many orders?"}],
        }
    )
    def test_schedule_without_webhook(self, shop_data):
        from django_ask_ai.surfaces.schedules import run_scheduled_ask
        from django_ask_ai.testing import mock_llm

        with mock_llm(
            returns=[
                {"type": "queryset_expr", "value": "Order.objects.count()"},
                "4.",
            ]
        ):
            run_scheduled_ask("no-hook")  # completes without posting


class TestBaseProviderHTTP:
    def test_post_json_success(self, monkeypatch):
        import urllib.request

        from django_ask_ai.providers.ollama import OllamaProvider

        class FakeResponse(io.BytesIO):
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_urlopen(request, timeout=None):
            return FakeResponse(json.dumps({"message": {"content": "pong"}}).encode())

        monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
        provider = OllamaProvider(model="m")
        response = provider.complete(system="", user="ping")
        assert response.text == "pong"
        assert provider.health() is True

    def test_default_health_uses_complete(self):
        from django_ask_ai.providers.base import BaseProvider, ProviderResponse

        class Tiny(BaseProvider):
            name = "tiny"

            def complete(self, **kwargs):
                return ProviderResponse(text="ok")

        assert Tiny(model="m").health() is True

    def test_entry_points_discovery_does_not_crash(self):
        from django_ask_ai.providers import base

        base._ENTRY_POINTS_LOADED = False
        base._load_entry_points()
        assert base._ENTRY_POINTS_LOADED


class TestWidgetFormEncoding:
    def test_form_post(self, client, support_user, shop_data):
        from django_ask_ai.testing import mock_llm

        client.force_login(support_user)
        with mock_llm(returns=[{"type": "prose_answer", "value": "hello"}]):
            response = client.post(
                "/ask/widget/", {"question": "summarize unusual refund patterns"}
            )
        assert response.json()["answer"] == "hello"

    def test_invalid_json_body(self, client, support_user):
        client.force_login(support_user)
        response = client.post("/ask/widget/", "not-json{", content_type="application/json")
        assert response.status_code == 400


class TestAPIEdges:
    def test_missing_question_400(self, client, support_user):
        client.force_login(support_user)
        response = client.post("/ask/", json.dumps({}), content_type="application/json")
        assert response.status_code == 400

    def test_user_without_scope_gets_human_answer(self, client, django_user_model):
        user = django_user_model.objects.create_user("lost", password="pw")
        client.force_login(user)
        response = client.post(
            "/ask/",
            json.dumps({"question": "how many orders?"}),
            content_type="application/json",
        )
        assert response.status_code == 200
        assert response.json()["blocked"]


class TestProviderJsonModeOff:
    def test_openai_without_json_schema_omits_response_format(self, monkeypatch):
        from django_ask_ai.providers.openai import OpenAIProvider

        provider = OpenAIProvider(model="m", api_key="k")
        capture = {}

        def fake(url, body, *, headers=None, timeout_s=20.0):
            capture["body"] = body
            return {"choices": [{"message": {"content": "x"}}], "usage": {}}

        monkeypatch.setattr(provider, "_post_json", fake)
        provider.complete(system="s", user="u", json_schema=None)
        assert "response_format" not in capture["body"]

    def test_gemini_without_json_schema(self, monkeypatch):
        from django_ask_ai.providers.gemini import GeminiProvider

        provider = GeminiProvider(model="m", api_key="k")
        capture = {}

        def fake(url, body, *, headers=None, timeout_s=20.0):
            capture["body"] = body
            return {"candidates": [{"content": {"parts": [{"text": "x"}]}}]}

        monkeypatch.setattr(provider, "_post_json", fake)
        provider.complete(system="s", user="u", json_schema=None)
        assert "responseMimeType" not in capture["body"]["generationConfig"]


class TestAPITableEnvelope:
    def test_rows_become_table(self, client, superuser, shop_data):
        from django_ask_ai.testing import mock_llm

        client.force_login(superuser)
        with mock_llm(
            returns=[
                {"type": "queryset_expr", "value": 'Order.objects.values("status", "total")'},
                "Here are the orders.",
            ]
        ):
            response = client.post(
                "/ask/",
                json.dumps({"question": "list order rows with status and totals"}),
                content_type="application/json",
            )
        data = response.json()
        assert "table" in data
        assert "status" in data["table"]["columns"]


class TestPipelineEdges:
    def test_url_lookup_output(self, shop_data):
        import django_ask_ai
        from django_ask_ai.testing import mock_llm

        with mock_llm(
            returns=[
                {"type": "url_lookup", "value": "order urls"},
                "Found admin URLs.",
            ]
        ):
            result = django_ask_ai.ask("which url shows orders?")
        assert result.output_type == "url_lookup"

    def test_traces_have_durations(self, shop_data):
        import django_ask_ai
        from django_ask_ai.testing import mock_llm

        with mock_llm(returns={"type": "prose_answer", "value": "ok"}):
            result = django_ask_ai.ask("summarize unusual refund patterns")
        stages = [t.stage for t in result.traces]
        assert "scope" in stages
        assert stages[0] == "scope"
        assert all(t.duration_ms >= 0 for t in result.traces)

    def test_audit_disabled(self, shop_data):
        import django_ask_ai
        from django_ask_ai.models import AskLog
        from django_ask_ai.testing import mock_llm

        with override_settings(ASK_AI={**BASE, "AUDIT": False}):
            before = AskLog.objects.count()
            with mock_llm(returns={"type": "prose_answer", "value": "ok"}):
                django_ask_ai.ask("summarize unusual refund patterns")
            assert AskLog.objects.count() == before

    def test_store_prompts_opt_in(self, shop_data):
        import django_ask_ai
        from django_ask_ai.models import AskLog
        from django_ask_ai.testing import mock_llm

        question = "summarize unusual refund patterns"
        with override_settings(ASK_AI={**BASE, "AUDIT_STORE_PROMPTS": True}):
            with mock_llm(returns={"type": "prose_answer", "value": "stored"}):
                django_ask_ai.ask(question)
        log = AskLog.objects.latest("created_at")
        assert log.prompt_text == question
        assert log.response_text == "stored"
