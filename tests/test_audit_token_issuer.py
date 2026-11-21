"""MCP over HTTP: AskLog records the token issuer next to the subject.

A token's ``sub`` is unique only within the issuer that minted it (RFC 7519
section 4.1.2; RFC 9068). With two identity providers, "alice" from one and
"alice" from the other are different people, but an audit row holding only
the subject cannot tell them apart. These tests pin that the issuer (``iss``)
is stored, cleaned and truncated, on accepted and refused calls alike.
"""

from types import SimpleNamespace

import pytest

from django_ask_ai.audit_context import (
    ISSUER_MAX,
    AuditContext,
    audit_context_from_token,
)
from django_ask_ai.models import AskLog
from django_ask_ai.surfaces import mcp, mcp_http
from django_ask_ai.testing import mock_llm

pytestmark = pytest.mark.django_db

RESOURCE = "https://shop.example.com/mcp"
COUNT = {"type": "queryset_expr", "value": "Order.objects.count()"}
IDP_A = "https://login.example.com"
IDP_B = "https://partner-idp.example.org"


def token(sub="support1", issuer=None, claims=None, resource=RESOURCE):
    fields = dict(
        token="secret-bearer-token",
        client_id="claude-desktop",
        scopes=[],
        resource=resource,
        subject=sub,
        claims=claims if claims is not None else {"iss": IDP_A},
    )
    if issuer is not None:
        fields["issuer"] = issuer
    return SimpleNamespace(**fields)


def ask_with(access_token):
    with mock_llm(returns=[COUNT, "There are 4 orders."]):
        return mcp_http.call_ask_tool_for_token(
            {"question": "how many orders?"},
            access_token=access_token,
            resource_server_url=RESOURCE,
            resolve_user=mcp_http.username_from_subject,
        )


class TestIssuerInAuditContext:
    def test_reads_iss_claim(self):
        assert audit_context_from_token(token()).token_issuer == IDP_A

    def test_issuer_attribute_wins_over_claim(self):
        ctx = audit_context_from_token(token(issuer=IDP_B))
        assert ctx.token_issuer == IDP_B

    def test_no_issuer_gives_empty_string(self):
        assert audit_context_from_token(token(claims={})).token_issuer == ""

    def test_issuer_is_cleaned_and_truncated(self):
        ctx = audit_context_from_token(token(claims={"iss": "https://x\r\nFAKE" + "y" * 500}))
        assert "\n" not in ctx.token_issuer and "\r" not in ctx.token_issuer
        assert len(ctx.token_issuer) == ISSUER_MAX

    def test_existing_positional_construction_still_works(self):
        ctx = AuditContext("partner-app", "alice")
        assert (ctx.client_id, ctx.token_subject, ctx.token_issuer) == (
            "partner-app",
            "alice",
            "",
        )


class TestAskLogStoresIssuer:
    def test_accepted_call_stores_issuer(self, support_user, shop_data):
        assert ask_with(token())["blocked"] is False
        log = AskLog.objects.latest("pk")
        assert (log.token_subject, log.token_issuer) == ("support1", IDP_A)

    def test_same_subject_from_two_issuers_is_told_apart(self, support_user, shop_data):
        ask_with(token(claims={"iss": IDP_A}))
        ask_with(token(claims={"iss": IDP_B}))
        pairs = list(
            AskLog.objects.order_by("pk").values_list("token_subject", "token_issuer")
        )
        assert pairs == [("support1", IDP_A), ("support1", IDP_B)]

    def test_refused_call_stores_issuer(self):
        result = mcp_http.call_ask_tool_for_token(
            {"question": "how many orders?"},
            access_token=token(sub="nobody", claims={"iss": IDP_B}),
            resource_server_url=RESOURCE,
            resolve_user=mcp_http.username_from_subject,
        )
        assert result["blocked"] is True
        log = AskLog.objects.get()
        assert (log.blocked_stage, log.token_issuer) == ("auth", IDP_B)

    def test_stdio_tool_leaves_issuer_empty(self, support_user, shop_data):
        with mock_llm(returns=[COUNT, "There are 4 orders."]):
            mcp.call_ask_tool({"question": "how many orders?"}, user=support_user)
        assert AskLog.objects.latest("pk").token_issuer == ""
