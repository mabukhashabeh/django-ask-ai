"""ASK_AI["AGENT_PROFILES"]: an agent can be given less than its user, never more.

An MCP client or agent that signs in as a person gets everything that person
can read. An agent profile narrows it: the agent sees only the profile's
models (the user's scope and view permissions still apply on top) and loses
the profile's excluded fields. A profile can only remove access: models it
lists that the scope does not show stay hidden, and superusers are narrowed
too. Every narrowed call is audited with ``scope="<scope>+agent:<profile>"``,
which also keeps cached answers from wider calls away from the agent.
"""

import pytest
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from django_ask_ai import ask
from django_ask_ai.conf import AskAISettings
from django_ask_ai.context.scopes import resolve_scope_for_user
from django_ask_ai.exceptions import AskConfigError, AskScopeError
from django_ask_ai.models import AskLog
from django_ask_ai.surfaces import mcp
from django_ask_ai.testing import mock_llm

pytestmark = [pytest.mark.security, pytest.mark.django_db]

PROFILES = {
    "orders-bot": {"models": ["testapp.Order"], "exclude": ["total"]},
    "whole-app": {"models": ["testapp"]},
}
CONF = {**settings.ASK_AI, "AGENT_PROFILES": PROFILES}


def _labels(user, profile):
    return {i.label for i in resolve_scope_for_user(user, agent_profile=profile).visible_index()}


def _ask(question, expr, user, profile, *repairs):
    returns = [{"type": "queryset_expr", "value": expr}, *repairs, "answer"]
    with mock_llm(returns=returns):
        return ask(question, user=user, agent_profile=profile)


class TestVisibility:
    def test_profile_narrows_the_schema(self, support_user):
        with override_settings(ASK_AI=CONF):
            assert _labels(support_user, None) == {
                "testapp.Order",
                "testapp.Shipment",
                "testapp.Customer",
            }
            assert _labels(support_user, "orders-bot") == {"testapp.Order"}

    def test_excluded_fields_and_relations_to_hidden_models_disappear(self, support_user):
        with override_settings(ASK_AI=CONF):
            (order,) = resolve_scope_for_user(
                support_user, agent_profile="orders-bot"
            ).visible_index()
        names = order.visible_field_names()
        assert "total" not in names
        assert "customer" not in names
        assert "status" in names

    def test_profile_cannot_widen_the_scope(self, support_user):
        # "whole-app" lists every testapp model; the support scope shows three
        with override_settings(ASK_AI=CONF):
            assert _labels(support_user, "whole-app") == _labels(support_user, None)
            assert "testapp.Payroll" not in _labels(support_user, "whole-app")

    def test_superusers_are_narrowed_too(self, superuser):
        with override_settings(ASK_AI=CONF):
            assert _labels(superuser, "orders-bot") == {"testapp.Order"}

    def test_narrowed_scope_has_its_own_name(self, support_user):
        with override_settings(ASK_AI=CONF):
            scope = resolve_scope_for_user(support_user, agent_profile="orders-bot")
        assert scope.name == "support+agent:orders-bot"


class TestExecution:
    def test_allowed_question_answers_and_audits_the_profile(self, support_user, shop_data):
        with override_settings(ASK_AI=CONF):
            result = _ask("how many orders?", "Order.objects.count()", support_user, "orders-bot")
        assert result.blocked is False
        assert result.payload == 4
        log = AskLog.objects.latest("pk")
        assert log.scope == "support+agent:orders-bot"
        assert log.user_id == support_user.pk

    @pytest.mark.parametrize(
        "expr",
        [
            "Customer.objects.count()",
            'Order.objects.filter(customer__country="Jordan").count()',
            "Order.objects.filter(customer__in=Customer.objects.all()).count()",
            'Order.objects.aggregate(s=Sum("total"))',
            "Order.objects.filter(total__gt=10).count()",
        ],
    )
    def test_models_and_fields_outside_the_profile_are_refused(
        self, expr, support_user, superuser, shop_data
    ):
        for user in (support_user, superuser):
            with override_settings(ASK_AI=CONF):
                result = _ask(
                    "how many orders by customer total?",
                    expr,
                    user,
                    "orders-bot",
                    {"type": "queryset_expr", "value": expr},
                )
            assert result.blocked is True, (user, expr)
            log = AskLog.objects.latest("pk")
            assert log.blocked is True
            assert log.scope.endswith("+agent:orders-bot")

    def test_unknown_profile_fails_closed_before_the_llm(self, support_user, shop_data):
        with override_settings(ASK_AI=CONF):
            with mock_llm(
                returns=[{"type": "queryset_expr", "value": "Order.objects.count()"}]
            ) as llm:
                result = ask("how many orders?", user=support_user, agent_profile="nope")
        assert result.blocked is True
        assert llm._calls == 0

    def test_unknown_profile_raises_for_direct_resolution(self, support_user):
        with override_settings(ASK_AI=CONF):
            with pytest.raises(AskScopeError):
                resolve_scope_for_user(support_user, agent_profile="nope")

    def test_cached_answers_from_the_wider_scope_are_not_reused(self, support_user, shop_data):
        conf = {**CONF, "CACHE_AGGREGATES_S": 60}
        with override_settings(ASK_AI=conf):
            wide = _ask("how many customers?", "Customer.objects.count()", support_user, None)
            assert wide.blocked is False
            narrow = _ask(
                "how many customers?",
                "Customer.objects.count()",
                support_user,
                "orders-bot",
                {"type": "queryset_expr", "value": "Customer.objects.count()"},
            )
        assert narrow.blocked is True


class TestMcp:
    def test_call_ask_tool_applies_the_profile(self, support_user, shop_data):
        with override_settings(ASK_AI=CONF):
            with mock_llm(
                returns=[{"type": "queryset_expr", "value": "Order.objects.count()"}, "4 orders."]
            ):
                result = mcp.call_ask_tool(
                    {"question": "how many orders?"}, user=support_user, agent_profile="orders-bot"
                )
        assert result["blocked"] is False
        assert result["scope"] == "support+agent:orders-bot"

    def test_profile_cannot_come_from_tool_arguments(self, support_user):
        with override_settings(ASK_AI=CONF):
            result = mcp.call_ask_tool(
                {"question": "how many orders?", "agent_profile": "whole-app"}, user=support_user
            )
        assert result["refusal"] == "unexpected_arguments"

    def test_build_server_refuses_an_unknown_profile(self, support_user):
        with override_settings(ASK_AI=CONF):
            with pytest.raises(AskConfigError):
                mcp.build_server(support_user, agent_profile="nope")

    def test_ask_mcp_command_refuses_an_unknown_profile(self, support_user):
        with override_settings(ASK_AI=CONF):
            with pytest.raises(CommandError):
                call_command("ask_mcp", "--username", "support1", "--agent-profile", "nope")

    def test_http_token_calls_apply_the_profile(self, support_user, shop_data):
        from types import SimpleNamespace

        from django_ask_ai.surfaces import mcp_http

        resource = "https://shop.example.com/mcp"
        token = SimpleNamespace(
            token="t", client_id="cli", scopes=[], resource=resource, subject="support1", claims={}
        )
        with override_settings(ASK_AI=CONF):
            with mock_llm(
                returns=[{"type": "queryset_expr", "value": "Customer.objects.count()"}] * 2 + ["x"]
            ):
                result = mcp_http.call_ask_tool_for_token(
                    {"question": "how many customers?"},
                    access_token=token,
                    resource_server_url=resource,
                    resolve_user=mcp_http.username_from_subject,
                    agent_profile="orders-bot",
                )
        assert result["blocked"] is True
        assert AskLog.objects.latest("pk").scope == "support+agent:orders-bot"


class TestSettings:
    @pytest.mark.parametrize(
        "profiles",
        [
            ["orders-bot"],
            {"orders-bot": ["testapp.Order"]},
            {"orders-bot": {"models": "testapp.Order"}},
            {"orders-bot": {"models": []}},
            {"orders-bot": {"models": ["testapp.Nope"]}},
            {"orders-bot": {"models": ["nope_app"]}},
            {"orders-bot": {"models": ["testapp.Order"], "widen": True}},
            {"orders-bot": {"models": ["testapp.Order"], "exclude": "total"}},
            {"bad name!": {"models": ["testapp.Order"]}},
            {"x" * 41: {"models": ["testapp.Order"]}},
        ],
    )
    def test_invalid_profiles_are_rejected_at_startup(self, profiles):
        with override_settings(ASK_AI={**settings.ASK_AI, "AGENT_PROFILES": profiles}):
            with pytest.raises(AskConfigError):
                AskAISettings().validate()

    def test_valid_profiles_pass(self):
        with override_settings(ASK_AI=CONF):
            AskAISettings().validate()
