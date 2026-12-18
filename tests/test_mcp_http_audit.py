"""MCP over HTTP: AskLog records which OAuth client asked, and for whom.

A shared HTTP endpoint is called by many clients (Claude, an IDE, a script)
on behalf of many users. The Django user alone does not say which client
made the call, so a leaked or misbehaving client could not be found or
revoked from the audit log. These tests pin what is stored: the client id
and the token subject, cleaned and truncated, and never the raw token.
"""

from types import SimpleNamespace

import pytest

from django_ask_ai.audit_context import (
    CLIENT_ID_MAX,
    SUBJECT_MAX,
    AuditContext,
    audit_context_from_token,
)
from django_ask_ai.engine.pipeline import Pipeline
from django_ask_ai.models import AskLog
from django_ask_ai.surfaces import mcp, mcp_http
from django_ask_ai.testing import mock_llm

pytestmark = pytest.mark.django_db

RESOURCE = "https://shop.example.com/mcp"
COUNT = {"type": "queryset_expr", "value": "Order.objects.count()"}
SECRET = "eyJhbGciOiJSUzI1NiJ9.secret-bearer-token"


def token(sub="support1", client_id="claude-desktop", claims=None):
    return SimpleNamespace(
        token=SECRET,
        client_id=client_id,
        scopes=[],
        resource=RESOURCE,
        subject=sub,
        claims=claims or {},
    )


def ask_with(access_token):
    with mock_llm(returns=[COUNT, "There are 4 orders."]):
        return mcp_http.call_ask_tool_for_token(
            {"question": "how many orders?"},
            access_token=access_token,
            resource_server_url=RESOURCE,
            resolve_user=mcp_http.username_from_subject,
        )


class TestAuditContextFromToken:
    def test_reads_client_id_and_subject(self):
        ctx = audit_context_from_token(token())
        assert ctx == AuditContext(client_id="claude-desktop", token_subject="support1")

    def test_falls_back_to_azp_and_sub_claims(self):
        ctx = audit_context_from_token(
            token(sub=None, client_id=None, claims={"azp": "ide-plugin", "sub": "support1"})
        )
        assert ctx == AuditContext(client_id="ide-plugin", token_subject="support1")

    def test_client_chosen_values_are_cleaned_and_truncated(self):
        # Dynamic client registration lets the client pick its own id/name.
        ctx = audit_context_from_token(
            token(sub="s" * 500, client_id="evil\r\nFAKE LOG" + "x" * 500)
        )
        assert "\n" not in ctx.client_id and "\r" not in ctx.client_id
        assert len(ctx.client_id) == CLIENT_ID_MAX
        assert len(ctx.token_subject) == SUBJECT_MAX

    def test_missing_token_gives_an_empty_context(self):
        assert audit_context_from_token(None) == AuditContext()


class TestAskLogRecordsTheClient:
    def test_http_call_stores_client_and_subject(self, support_user, shop_data):
        result = ask_with(token())
        assert result["blocked"] is False
        log = AskLog.objects.latest("pk")
        assert (log.surface, log.user_id) == ("mcp_http", support_user.pk)
        assert (log.client_id, log.token_subject) == ("claude-desktop", "support1")

    def test_two_clients_for_one_user_are_told_apart(self, support_user, shop_data):
        ask_with(token(client_id="claude-desktop"))
        ask_with(token(client_id="nightly-script"))
        clients = list(
            AskLog.objects.filter(user=support_user)
            .order_by("pk")
            .values_list("client_id", flat=True)
        )
        assert clients == ["claude-desktop", "nightly-script"]

    def test_raw_token_is_never_stored(self, support_user, shop_data, settings):
        settings.ASK_AI = {**getattr(settings, "ASK_AI", {}), "AUDIT_STORE_PROMPTS": True}
        ask_with(token())
        log = AskLog.objects.latest("pk")
        stored = " ".join(str(getattr(log, f.attname)) for f in AskLog._meta.concrete_fields)
        assert SECRET not in stored

    def test_blocked_question_is_still_attributed_to_the_client(self, support_user, shop_data):
        with mock_llm(returns=["unused"]):
            mcp_http.call_ask_tool_for_token(
                {"question": "delete all orders"},
                access_token=token(),
                resource_server_url=RESOURCE,
                resolve_user=mcp_http.username_from_subject,
            )
        log = AskLog.objects.latest("pk")
        assert log.blocked is True
        assert log.client_id == "claude-desktop"


class TestOtherSurfacesUnchanged:
    def test_stdio_tool_leaves_client_fields_empty(self, support_user, shop_data):
        with mock_llm(returns=[COUNT, "There are 4 orders."]):
            mcp.call_ask_tool({"question": "how many orders?"}, user=support_user)
        log = AskLog.objects.latest("pk")
        assert (log.surface, log.client_id, log.token_subject) == ("mcp", "", "")

    def test_pipeline_accepts_an_explicit_context(self, support_user, shop_data):
        with mock_llm(returns=[COUNT, "There are 4 orders."]):
            Pipeline().run(
                "how many orders?",
                user=support_user,
                surface="api",
                audit_context=AuditContext(client_id="partner-app"),
            )
        assert AskLog.objects.latest("pk").client_id == "partner-app"
