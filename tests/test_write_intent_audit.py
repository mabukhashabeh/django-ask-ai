"""Write-intent refusals are audited with an error class.

Questions such as "delete all orders" are refused in code before any LLM
call (blocked_stage="write_intent"). The AskLog row must say why, like every
other block, so audits can count refused write attempts.
"""

import pytest

from django_ask_ai.engine.pipeline import Pipeline
from django_ask_ai.exceptions import AskValidationError
from django_ask_ai.models import AskLog
from django_ask_ai.testing import mock_llm

pytestmark = pytest.mark.django_db


def test_write_intent_refusal_records_error_class(shop_data):
    result = Pipeline().run("delete all orders")
    assert result.blocked
    log = AskLog.objects.get(pk=result.audit_id)
    assert log.blocked
    assert log.blocked_stage == "write_intent"
    assert log.error_class == "AskWriteIntentError"
    assert log.error_detail


def test_write_intent_error_is_a_validation_error():
    from django_ask_ai import exceptions

    assert issubclass(exceptions.AskWriteIntentError, AskValidationError)


def test_write_intent_refusal_never_calls_the_llm(shop_data):
    with mock_llm(returns={"type": "prose_answer", "value": "should not run"}) as provider:
        result = Pipeline().run("update all orders to paid")
    assert result.blocked
    assert result.blocked_stage == "write_intent"
    assert result.answer.startswith("I can only answer read-only questions.")
    assert provider.seen_prompts == []
