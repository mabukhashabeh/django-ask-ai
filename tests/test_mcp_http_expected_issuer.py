"""MCP over HTTP: only tokens from the issuers you trust may name a user.

A ``TokenVerifier`` that accepts tokens from more than one authorization
server (a shared JWKS, a multi-tenant identity provider, a partner IdP added
later) hands this module tokens whose ``sub`` was chosen by any of them. The
built-in ``username_from_subject`` resolver then maps "alice" from a foreign
issuer onto the local user "alice". The issuer is already recorded in
``AskLog`` (0022); these tests pin that it is also *checked*: with
``expected_issuers`` set, a token from any other issuer, or with no issuer at
all, is refused before the user is resolved, and the refusal is audited as
``wrong_issuer``.
"""

import asyncio
from types import SimpleNamespace

import pytest

from django_ask_ai.exceptions import AskScopeError
from django_ask_ai.models import AskLog
from django_ask_ai.surfaces import mcp_http
from django_ask_ai.testing import mock_llm

pytestmark = pytest.mark.django_db

RESOURCE = "https://shop.example.com/mcp"
OUR_IDP = "https://login.example.com"
PARTNER_IDP = "https://partner-idp.example.org"
COUNT = {"type": "queryset_expr", "value": "Order.objects.count()"}


def token(sub="support1", iss=OUR_IDP, issuer=None):
    fields = dict(
        token="secret-bearer-token",
        client_id="claude-desktop",
        scopes=[],
        resource=RESOURCE,
        subject=sub,
        claims={} if iss is None else {"iss": iss},
    )
    if issuer is not None:
        fields["issuer"] = issuer
    return SimpleNamespace(**fields)


def resolve(access_token, expected_issuers):
    return mcp_http.user_for_access_token(
        access_token,
        resource_server_url=RESOURCE,
        resolve_user=mcp_http.username_from_subject,
        expected_issuers=expected_issuers,
    )


class TestUserForAccessToken:
    def test_token_from_a_trusted_issuer_is_accepted(self, support_user):
        assert resolve(token(), [OUR_IDP]) == support_user

    def test_any_of_several_trusted_issuers_is_accepted(self, support_user):
        assert resolve(token(iss=PARTNER_IDP), [OUR_IDP, PARTNER_IDP]) == support_user

    def test_trailing_slash_is_the_same_issuer(self, support_user):
        assert resolve(token(iss=OUR_IDP + "/"), [OUR_IDP]) == support_user
        assert resolve(token(), [OUR_IDP + "/"]) == support_user

    def test_issuer_attribute_is_checked_before_the_claim(self, support_user):
        forged = token(iss=OUR_IDP, issuer=PARTNER_IDP)
        with pytest.raises(AskScopeError) as exc:
            resolve(forged, [OUR_IDP])
        assert exc.value.user_message == mcp_http.WRONG_ISSUER

    @pytest.mark.parametrize(
        "bad_token",
        [
            token(iss=PARTNER_IDP),  # same "support1", minted by someone else
            token(iss=None),  # verifier did not say who issued it
            token(iss=""),
            token(iss="https://login.example.com.evil.test"),  # prefix is not a match
        ],
    )
    def test_other_or_missing_issuer_is_refused(self, support_user, bad_token):
        with pytest.raises(AskScopeError) as exc:
            resolve(bad_token, [OUR_IDP])
        assert exc.value.user_message == mcp_http.WRONG_ISSUER

    def test_issuer_is_checked_before_the_resolver_runs(self, support_user):
        calls = []

        def spy(access_token):
            calls.append(access_token)
            return support_user

        with pytest.raises(AskScopeError):
            mcp_http.user_for_access_token(
                token(iss=PARTNER_IDP),
                resource_server_url=RESOURCE,
                resolve_user=spy,
                expected_issuers=[OUR_IDP],
            )
        assert calls == []

    def test_without_expected_issuers_nothing_changes(self, support_user):
        assert resolve(token(iss=PARTNER_IDP), None) == support_user


class TestRefusalIsAudited:
    def test_wrong_issuer_writes_a_blocked_row_and_skips_the_llm(self, support_user):
        with mock_llm(returns=["unused"]) as provider:
            result = mcp_http.call_ask_tool_for_token(
                {"question": "how many orders?"},
                access_token=token(iss=PARTNER_IDP),
                resource_server_url=RESOURCE,
                resolve_user=mcp_http.username_from_subject,
                expected_issuers=[OUR_IDP],
            )
        assert result["blocked"] is True
        assert result["answer"] == mcp_http.WRONG_ISSUER
        assert provider._calls == 0
        log = AskLog.objects.get(surface="mcp_http")
        assert log.user is None
        assert log.blocked_stage == "auth"
        assert log.error_detail == "wrong_issuer"
        assert log.token_issuer == PARTNER_IDP
        assert log.token_subject == "support1"

    def test_trusted_issuer_runs_as_the_user(self, support_user, shop_data):
        with mock_llm(returns=[COUNT, "There are 4 orders."]):
            result = mcp_http.call_ask_tool_for_token(
                {"question": "how many orders?"},
                access_token=token(),
                resource_server_url=RESOURCE,
                resolve_user=mcp_http.username_from_subject,
                expected_issuers=[OUR_IDP],
            )
        assert result["blocked"] is False
        log = AskLog.objects.get(surface="mcp_http")
        assert log.user == support_user
        assert log.token_issuer == OUR_IDP


class FakeVerifier:
    async def verify_token(self, raw):
        return None


def build(**overrides):
    options = {
        "token_verifier": FakeVerifier(),
        "resolve_user": mcp_http.username_from_subject,
        "issuer_url": OUR_IDP,
        "resource_server_url": RESOURCE,
        **overrides,
    }
    return mcp_http.build_http_server(**options)


@pytest.mark.django_db(transaction=True)
class TestBuildHttpServer:
    def _ask_as(self, server, access):
        from mcp.server.auth.middleware.auth_context import auth_context_var
        from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser

        async def run():
            reset = auth_context_var.set(AuthenticatedUser(access))
            try:
                with mock_llm(returns=[COUNT, "done"]):
                    return await server.call_tool("ask", {"question": "how many orders?"})
            finally:
                auth_context_var.reset(reset)

        return asyncio.run(run())

    def _access(self, iss):
        pytest.importorskip("mcp")
        from mcp.server.auth.provider import AccessToken

        if "claims" not in AccessToken.model_fields:
            pytest.skip("this mcp SDK has no AccessToken.claims")
        claims = {} if iss is None else {"iss": iss}
        return AccessToken(
            token="t",
            client_id="cli",
            scopes=[],
            resource=RESOURCE,
            subject="support1",
            claims=claims,
        )

    def test_built_in_resolver_trusts_only_the_advertised_issuer(self, support_user, shop_data):
        pytest.importorskip("mcp")  # build() imports the SDK
        server = build()
        self._ask_as(server, self._access(OUR_IDP))
        self._ask_as(server, self._access(PARTNER_IDP))
        self._ask_as(server, self._access(None))
        logs = list(AskLog.objects.filter(surface="mcp_http").order_by("pk"))
        assert [(log.user_id, log.error_detail) for log in logs] == [
            (support_user.pk, ""),
            (None, "wrong_issuer"),
            (None, "wrong_issuer"),
        ]

    def test_explicit_list_adds_a_partner_issuer(self, support_user, shop_data):
        pytest.importorskip("mcp")  # build() imports the SDK
        server = build(expected_issuers=[OUR_IDP, PARTNER_IDP])
        self._ask_as(server, self._access(PARTNER_IDP))
        log = AskLog.objects.get(surface="mcp_http")
        assert log.user_id == support_user.pk

    def test_custom_resolver_without_a_list_is_not_checked(self, support_user, shop_data):
        pytest.importorskip("mcp")  # build() imports the SDK
        server = build(resolve_user=lambda t: mcp_http.username_from_subject(t))
        self._ask_as(server, self._access(None))
        log = AskLog.objects.get(surface="mcp_http")
        assert log.user_id == support_user.pk

    def test_empty_list_is_a_configuration_error(self):
        from django.core.exceptions import ImproperlyConfigured

        with pytest.raises(ImproperlyConfigured):
            build(expected_issuers=[])
        with pytest.raises(ImproperlyConfigured):
            build(expected_issuers=["", "  "])
