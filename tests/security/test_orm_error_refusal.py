"""ORM errors in a generated expression become clean, audited refusals.

A validated expression can still be rejected by Django when it is built or
run: Concat/Coalesce over mixed field types raise FieldError ("You must set
output_field"), and an annotation named like a model field raises ValueError.
These escaped ask() as raw exceptions: an unhandled 500 with ORM internals and
no AskLog row. They are now AskValidationError (matched_pattern="orm-error"),
so the pipeline audits them, gives the model one repair attempt, and shows the
user a plain message. Django's "Choices are: ..." field listing is never
passed on, because it names fields the scope hides.
"""

import pytest

from django_ask_ai.context.scopes import ResolvedScope
from django_ask_ai.engine.executor import run_queryset_expression
from django_ask_ai.engine.validator import QuerysetValidator
from django_ask_ai.exceptions import AskValidationError
from django_ask_ai.models import AskLog
from django_ask_ai.testing import mock_llm

pytestmark = [pytest.mark.security, pytest.mark.django_db]

MIXED_CONCAT = 'Order.objects.annotate(x=Concat("status", "total")).values("x")'
MIXED_COALESCE = 'Order.objects.annotate(x=Coalesce("status", "total")).values("x")'
NAME_CLASH = 'Order.objects.annotate(total=Count("id")).values("total")'
QUESTION = "list a combined label for each of my orders"


@pytest.fixture
def validator():
    from tests.testapp.models import Order

    return QuerysetValidator({"Order": Order}, {"id", "status", "total", "unknown_field"})


def _run(expr, validator):
    scope = ResolvedScope(name="t", schema="__all__")
    result, _qs, _expr = run_queryset_expression(
        expr, validator, user=None, scope=scope, excluded_fields=set()
    )
    return result.payload


@pytest.mark.parametrize("expr", [MIXED_CONCAT, MIXED_COALESCE, NAME_CLASH])
def test_orm_error_becomes_validation_error(expr, validator, shop_data):
    with pytest.raises(AskValidationError) as exc:
        _run(expr, validator)
    assert exc.value.matched_pattern == "orm-error"


def test_orm_error_in_terminal_call_is_refused(validator, shop_data):
    expr = 'Order.objects.aggregate(x=Concat("status", "total"))'
    with pytest.raises(AskValidationError) as exc:
        _run(expr, validator)
    assert exc.value.matched_pattern == "orm-error"


def test_orm_error_never_lists_model_fields(validator, shop_data):
    # Django's FieldError lists every concrete field, hidden ones included
    with pytest.raises(AskValidationError) as exc:
        _run('Order.objects.values("unknown_field")', validator)
    detail = str(exc.value)
    assert "Choices are" not in detail
    assert "internal_margin" not in detail


def test_orm_error_user_message_is_plain(validator, shop_data):
    with pytest.raises(AskValidationError) as exc:
        _run(MIXED_CONCAT, validator)
    message = exc.value.user_message
    assert "output_field" not in message
    assert "FieldError" not in message


def test_orm_error_keeps_the_cause_for_debugging(validator, shop_data):
    from django.core.exceptions import FieldError

    with pytest.raises(AskValidationError) as exc:
        _run(MIXED_CONCAT, validator)
    assert isinstance(exc.value.__cause__, FieldError)


@pytest.mark.parametrize("expr", [MIXED_CONCAT, NAME_CLASH])
def test_ask_refuses_and_audits_orm_error(expr, customer_user, shop_data):
    from tests.testapp.models import Order

    # the first attempt and the one repair attempt both fail in the ORM
    with mock_llm(returns=[{"type": "queryset_expr", "value": expr}] * 2):
        result = Order.objects.ask(QUESTION, user=customer_user)
    assert result.blocked
    assert "output_field" not in result.answer
    log = AskLog.objects.get(pk=result.audit_id)
    assert log.blocked
    assert log.error_class == "AskValidationError"


def test_repair_round_can_recover_from_orm_error(customer_user, shop_data):
    from tests.testapp.models import Order

    fixed = 'Order.objects.values("status")'
    with mock_llm(
        returns=[
            {"type": "queryset_expr", "value": MIXED_CONCAT},
            {"type": "queryset_expr", "value": fixed},
        ]
    ):
        result = Order.objects.ask(QUESTION, user=customer_user)
    assert not result.blocked


def test_valid_expression_still_runs(validator, shop_data):
    rows = _run('Order.objects.values("status")', validator)
    assert rows
