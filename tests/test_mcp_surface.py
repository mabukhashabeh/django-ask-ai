"""MCP surface: the ask tool runs as one authenticated Django user."""

import sys

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.management import call_command
from django.core.management.base import CommandError

from django_ask_ai.models import AskLog
from django_ask_ai.surfaces import mcp
from django_ask_ai.testing import mock_llm

pytestmark = pytest.mark.django_db


def _hide_mcp_sdk(monkeypatch):
    monkeypatch.setitem(sys.modules, "mcp.server.mcpserver", None)
    monkeypatch.setitem(sys.modules, "mcp.server.fastmcp", None)


class TestCallAskTool:
    def test_answers_as_the_user_and_audits_surface_mcp(self, support_user, shop_data):
        with mock_llm(
            returns=[
                {"type": "queryset_expr", "value": "Order.objects.count()"},
                "There are 4 orders.",
            ]
        ):
            result = mcp.call_ask_tool({"question": "how many orders?"}, user=support_user)
        assert result["blocked"] is False
        assert result["answer"] == "There are 4 orders."
        assert result["scope"] == "support"
        log = AskLog.objects.latest("pk")
        assert log.surface == "mcp"
        assert log.user_id == support_user.pk

    @pytest.mark.parametrize("anonymous", [None, AnonymousUser()])
    def test_no_user_never_reaches_the_trusted_default_scope(self, anonymous, shop_data):
        # ask(user=None) means "trusted in-process call" and uses the default
        # scope; the MCP surface must refuse instead of passing None through.
        with mock_llm(returns=[{"type": "queryset_expr", "value": "Order.objects.count()"}]) as llm:
            result = mcp.call_ask_tool({"question": "how many orders?"}, user=anonymous)
        assert result["blocked"] is True
        assert result["refusal"] == "unauthenticated"
        assert llm._calls == 0
        assert not AskLog.objects.exists()

    def test_inactive_user_is_refused(self, support_user, shop_data):
        support_user.is_active = False
        support_user.save()
        result = mcp.call_ask_tool({"question": "how many orders?"}, user=support_user)
        assert result["blocked"] is True
        assert result["refusal"] == "unauthenticated"

    @pytest.mark.parametrize("extra", [{"scope": "default"}, {"user": "admin1"}])
    def test_scope_and_user_cannot_come_from_arguments(self, support_user, extra):
        result = mcp.call_ask_tool({"question": "how many orders?", **extra}, user=support_user)
        assert result["blocked"] is True
        assert result["refusal"] == "unexpected_arguments"

    def test_missing_question(self, support_user):
        result = mcp.call_ask_tool({}, user=support_user)
        assert result["refusal"] == "missing_question"

    def test_user_without_scope_gets_blocked_answer_not_exception(self, django_user_model):
        user = django_user_model.objects.create_user("noscope", password="pw")
        result = mcp.call_ask_tool({"question": "how many orders?"}, user=user)
        assert result["blocked"] is True

    def test_writes_are_still_refused(self, support_user, shop_data):
        with mock_llm(returns=[{"type": "queryset_expr", "value": "Order.objects.all().delete()"}]):
            result = mcp.call_ask_tool({"question": "delete all orders"}, user=support_user)
        assert result["blocked"] is True
        from tests.testapp.models import Order

        assert Order.objects.count() == 4

    def test_input_schema_only_accepts_a_question(self):
        assert mcp.TOOL_INPUT_SCHEMA["required"] == ["question"]
        assert mcp.TOOL_INPUT_SCHEMA["additionalProperties"] is False
        assert set(mcp.TOOL_INPUT_SCHEMA["properties"]) == {"question"}


class TestBuildServer:
    def test_refuses_without_a_user(self):
        from django_ask_ai.exceptions import AskScopeError

        with pytest.raises(AskScopeError):
            mcp.build_server(None)

    def test_missing_sdk_gives_install_hint(self, support_user, monkeypatch):
        _hide_mcp_sdk(monkeypatch)
        with pytest.raises(ImportError, match=r"django-ask-ai\[mcp\]"):
            mcp.build_server(support_user)


    @pytest.mark.django_db(transaction=True)
    def test_sdk_server_lists_and_calls_the_tool(self, support_user, shop_data):
        pytest.importorskip("mcp")
        import asyncio

        server = mcp.build_server(support_user)

        async def exercise():
            tools = await server.list_tools()
            with mock_llm(
                returns=[
                    {"type": "queryset_expr", "value": "Order.objects.count()"},
                    "There are 4 orders.",
                ]
            ):
                called = await server.call_tool("ask", {"question": "how many orders?"})
            return tools, called

        tools, called = asyncio.run(exercise())
        assert [tool.name for tool in tools] == ["ask"]
        assert "There are 4 orders." in str(called)
        assert AskLog.objects.filter(surface="mcp", user=support_user).exists()


class TestAskMcpCommand:
    def test_unknown_user(self):
        with pytest.raises(CommandError, match="No user named"):
            call_command("ask_mcp", "--username", "nobody")

    def test_inactive_user(self, support_user):
        support_user.is_active = False
        support_user.save()
        with pytest.raises(CommandError, match="inactive"):
            call_command("ask_mcp", "--username", support_user.username)

    def test_missing_sdk_is_a_command_error(self, support_user, monkeypatch):
        _hide_mcp_sdk(monkeypatch)
        with pytest.raises(CommandError, match=r"django-ask-ai\[mcp\]"):
            call_command("ask_mcp", "--username", support_user.username)

    def test_serves_stdio_as_that_user(self, support_user, monkeypatch):
        served = {}

        class FakeServer:
            def run(self, transport):
                served["transport"] = transport

        def fake_build(user):
            served["user"] = user
            return FakeServer()

        monkeypatch.setattr(mcp, "build_server", fake_build)
        call_command("ask_mcp", "--username", support_user.username)
        assert served == {"user": support_user, "transport": "stdio"}
