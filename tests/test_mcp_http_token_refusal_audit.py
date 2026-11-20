"""MCP over HTTP: calls refused before a user is known are still audited.

The bearer middleware only lets through tokens your ``TokenVerifier``
accepted. A token that verifies but was minted for another API, or whose
subject is not an active user here, used to get a blocked answer with no
``AskLog`` row at all, so replayed or mis-issued tokens left no trace in the
audit log. These tests pin that each such refusal now writes one blocked row
with the reason and the token's client id and subject (never the token).
"""

from types import SimpleNamespace

import pytest

from django_ask_ai.models import AskLog
from django_ask_ai.surfaces import mcp_http
from django_ask_ai.testing import mock_llm

pytestmark = pytest.mark.django_db

RESOURCE = "https://shop.example.com/mcp"
OTHER_RESOURCE = "https://billing.example.com/mcp"
SECRET = "eyJhbGciOiJSUzI1NiJ9.secret-bearer-token"


def token(sub="support1", client_id="claude-desktop", resource=RESOURCE):
    return SimpleNamespace(
        token=SECRET,
        client_id=client_id,
        scopes=[],
        resource=resource,
        subject=sub,
        claims={},
    )


def call(access_token, question="how many orders?", resolve_user=None):
    with mock_llm(returns=["unused"]) as provider:
        result = mcp_http.call_ask_tool_for_token(
            {"question": question},
            access_token=access_token,
            resource_server_url=RESOURCE,
            resolve_user=resolve_user or mcp_http.username_from_subject,
        )
    return result, provider


def only_log():
    logs = list(AskLog.objects.all())
    assert len(logs) == 1, logs
    return logs[0]


class TestRefusalsAreAudited:
    def test_missing_token(self):
        result, provider = call(None)
        assert result["blocked"] is True and result["refusal"] == "unauthenticated"
        log = only_log()
        assert log.user_id is None
        assert (log.surface, log.blocked, log.blocked_stage) == ("mcp_http", True, "auth")
        assert (log.error_class, log.error_detail) == ("AskScopeError", "no_token")
        assert (log.client_id, log.token_subject) == ("", "")
        assert log.question == "how many orders?"
        assert provider._calls == 0  # refused before any LLM call

    def test_token_for_another_server_records_its_client(self, support_user):
        call(token(resource=OTHER_RESOURCE))
        log = only_log()
        assert (log.error_class, log.error_detail) == ("AskScopeError", "wrong_resource")
        assert (log.client_id, log.token_subject) == ("claude-desktop", "support1")
        assert log.user_id is None  # never attributed to the user the token names

    def test_unknown_subject(self):
        call(token(sub="ghost"))
        log = only_log()
        assert log.error_detail == "no_user"
        assert log.token_subject == "ghost"

    def test_inactive_user(self, support_user):
        support_user.is_active = False
        support_user.save()
        call(token())
        log = only_log()
        assert (log.error_detail, log.user_id) == ("no_user", None)

    def test_resolver_that_raises(self):
        def broken(_token):
            raise RuntimeError("directory down")

        call(token(), resolve_user=broken)
        assert only_log().error_detail == "no_user"


class TestWhatIsStored:
    def test_raw_token_is_never_stored(self, settings):
        settings.ASK_AI = {**getattr(settings, "ASK_AI", {}), "AUDIT_STORE_PROMPTS": True}
        call(token(sub="ghost"))
        log = only_log()
        stored = " ".join(str(getattr(log, f.attname)) for f in AskLog._meta.concrete_fields)
        assert SECRET not in stored

    def test_long_question_is_capped(self):
        call(None, question="x" * 50_000)
        assert len(only_log().question) == mcp_http.REFUSED_QUESTION_MAX

    def test_client_chosen_values_are_cleaned(self):
        call(token(sub="ghost", client_id="evil\r\nFAKE LOG"))
        assert "\n" not in only_log().client_id


class TestSettingsAndFailures:
    def test_audit_off_writes_nothing(self, settings):
        settings.ASK_AI = {**getattr(settings, "ASK_AI", {}), "AUDIT": False}
        result, _ = call(None)
        assert result["blocked"] is True
        assert AskLog.objects.count() == 0

    def test_audit_failure_still_refuses(self, monkeypatch):
        def boom(**_kwargs):
            raise RuntimeError("db down")

        monkeypatch.setattr(AskLog.objects, "create", boom)
        result, _ = call(None)
        assert result["blocked"] is True and result["refusal"] == "unauthenticated"

    def test_accepted_call_still_writes_exactly_one_row(self, support_user, shop_data):
        with mock_llm(
            returns=[
                {"type": "queryset_expr", "value": "Order.objects.count()"},
                "There are 4 orders.",
            ]
        ):
            mcp_http.call_ask_tool_for_token(
                {"question": "how many orders?"},
                access_token=token(),
                resource_server_url=RESOURCE,
                resolve_user=mcp_http.username_from_subject,
            )
        log = only_log()
        assert (log.user_id, log.blocked_stage) == (support_user.pk, "")
