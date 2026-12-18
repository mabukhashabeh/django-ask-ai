"""MCP over HTTP: each request's bearer token decides the Django user."""

import asyncio
from types import SimpleNamespace

import pytest
from django.core.exceptions import ImproperlyConfigured

from django_ask_ai.exceptions import AskScopeError
from django_ask_ai.models import AskLog
from django_ask_ai.surfaces import mcp_http
from django_ask_ai.testing import mock_llm

pytestmark = pytest.mark.django_db

RESOURCE = "https://shop.example.com/mcp"
ISSUER = "https://auth.example.com"
COUNT = {"type": "queryset_expr", "value": "Order.objects.count()"}


def token(sub="support1", resource=RESOURCE, **extra):
    return SimpleNamespace(
        token="t", client_id="cli", scopes=[], resource=resource, subject=sub, claims={}, **extra
    )


def resolve_by_sub(access_token):
    return mcp_http.username_from_subject(access_token)


class TestUserForAccessToken:
    def test_maps_the_token_to_its_user(self, support_user):
        user = mcp_http.user_for_access_token(
            token(), resource_server_url=RESOURCE, resolve_user=resolve_by_sub
        )
        assert user == support_user

    def test_trailing_slash_is_the_same_resource(self, support_user):
        user = mcp_http.user_for_access_token(
            token(resource=RESOURCE + "/"),
            resource_server_url=RESOURCE,
            resolve_user=resolve_by_sub,
        )
        assert user == support_user

    @pytest.mark.parametrize(
        "bad_token, message",
        [
            (None, mcp_http.NO_TOKEN),
            (token(resource="https://other.example.com/mcp"), mcp_http.WRONG_RESOURCE),
            (token(resource=None), mcp_http.WRONG_RESOURCE),  # verifier must state the audience
            (token(sub="nobody"), mcp_http.NO_USER),
            (token(sub=None), mcp_http.NO_USER),
        ],
    )
    def test_fails_closed(self, support_user, bad_token, message):
        with pytest.raises(AskScopeError) as exc:
            mcp_http.user_for_access_token(
                bad_token, resource_server_url=RESOURCE, resolve_user=resolve_by_sub
            )
        assert exc.value.user_message == message

    def test_inactive_user_is_refused(self, support_user):
        support_user.is_active = False
        support_user.save()
        with pytest.raises(AskScopeError):
            mcp_http.user_for_access_token(
                token(), resource_server_url=RESOURCE, resolve_user=resolve_by_sub
            )

    def test_resolver_error_never_falls_back_to_a_user(self):
        def broken(_token):
            raise RuntimeError("directory down")

        with pytest.raises(AskScopeError) as exc:
            mcp_http.user_for_access_token(
                token(), resource_server_url=RESOURCE, resolve_user=broken
            )
        assert exc.value.user_message == mcp_http.NO_USER

    def test_subject_can_come_from_claims(self, support_user):
        access = token(sub=None)
        access.claims = {"sub": "support1"}
        assert mcp_http.username_from_subject(access) == support_user


class TestCallAskToolForToken:
    def test_runs_as_the_token_user_and_audits_surface(self, support_user, shop_data):
        with mock_llm(returns=[COUNT, "There are 4 orders."]):
            result = mcp_http.call_ask_tool_for_token(
                {"question": "how many orders?"},
                access_token=token(),
                resource_server_url=RESOURCE,
                resolve_user=resolve_by_sub,
            )
        assert result["blocked"] is False
        assert result["scope"] == "support"
        log = AskLog.objects.latest("pk")
        assert (log.surface, log.user_id) == ("mcp_http", support_user.pk)

    def test_foreign_token_is_refused_before_the_llm(self, support_user, shop_data):
        with mock_llm(returns=["unused"]) as llm:
            result = mcp_http.call_ask_tool_for_token(
                {"question": "how many orders?"},
                access_token=token(resource="https://other.example.com/mcp"),
                resource_server_url=RESOURCE,
                resolve_user=resolve_by_sub,
            )
        assert result == {
            "answer": mcp_http.WRONG_RESOURCE,
            "blocked": True,
            "refusal": "unauthenticated",
        }
        assert llm._calls == 0
        # Audited as a refusal with no user (see test_mcp_http_token_refusal_audit.py).
        log = AskLog.objects.get()
        assert (log.user_id, log.blocked_stage, log.error_detail) == (
            None,
            "auth",
            "wrong_resource",
        )

    def test_arguments_still_cannot_pick_the_user(self, support_user):
        result = mcp_http.call_ask_tool_for_token(
            {"question": "orders?", "user": "admin1"},
            access_token=token(),
            resource_server_url=RESOURCE,
            resolve_user=resolve_by_sub,
        )
        assert result["refusal"] == "unexpected_arguments"


class FakeVerifier:
    async def verify_token(self, raw):
        return None


class TestBuildHttpServer:
    @pytest.mark.parametrize(
        "overrides",
        [
            {"token_verifier": None},
            {"resolve_user": None},
            {"resource_server_url": ""},
            {"issuer_url": ""},
        ],
    )
    def test_refuses_an_unauthenticated_configuration(self, overrides):
        options = {
            "token_verifier": FakeVerifier(),
            "resolve_user": resolve_by_sub,
            "issuer_url": ISSUER,
            "resource_server_url": RESOURCE,
            **overrides,
        }
        with pytest.raises(ImproperlyConfigured):
            mcp_http.build_http_server(**options)

    @pytest.mark.django_db(transaction=True)
    def test_one_process_answers_each_token_as_its_own_user(
        self, support_user, customer_user, shop_data
    ):
        pytest.importorskip("mcp")
        from mcp.server.auth.middleware.auth_context import auth_context_var
        from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
        from mcp.server.auth.provider import AccessToken

        alice = shop_data["customers"][0]
        alice.user = customer_user
        alice.save()
        server = mcp_http.build_http_server(
            token_verifier=FakeVerifier(),
            resolve_user=resolve_by_sub,
            issuer_url=ISSUER,
            resource_server_url=RESOURCE,
        )

        if "subject" not in AccessToken.model_fields:
            pytest.skip("this mcp SDK has no AccessToken.subject")

        async def ask_as(sub):
            access = AccessToken(
                token="t-" + sub, client_id="cli", scopes=[], resource=RESOURCE, subject=sub
            )
            reset = auth_context_var.set(AuthenticatedUser(access))
            try:
                with mock_llm(returns=[COUNT, "done"]):
                    return await server.call_tool("ask", {"question": "how many orders?"})
            finally:
                auth_context_var.reset(reset)

        async def anonymous():
            with mock_llm(returns=["unused"]):
                return await server.call_tool("ask", {"question": "how many orders?"})

        asyncio.run(ask_as("support1"))
        asyncio.run(ask_as("customer1"))
        refused = asyncio.run(anonymous())

        logs = list(AskLog.objects.filter(surface="mcp_http").order_by("pk"))
        assert [(log.user_id, log.scope) for log in logs] == [
            (support_user.pk, "support"),
            (customer_user.pk, "customer"),
            (None, ""),  # the call without a token, audited as a refusal
        ]
        assert logs[-1].error_detail == "no_token"
        assert mcp_http.NO_TOKEN in str(refused)

    def test_http_request_without_a_token_gets_401_with_metadata(self):
        pytest.importorskip("mcp")
        starlette_testclient = pytest.importorskip("starlette.testclient")
        server = mcp_http.build_http_server(
            token_verifier=FakeVerifier(),
            resolve_user=resolve_by_sub,
            issuer_url=ISSUER,
            resource_server_url=RESOURCE,
        )
        client = starlette_testclient.TestClient(server.streamable_http_app())
        response = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
        assert response.status_code == 401
        assert "resource_metadata=" in response.headers.get("www-authenticate", "")
