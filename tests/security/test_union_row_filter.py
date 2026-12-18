"""union() under a row-filtered scope is refused cleanly and audited.

Django cannot filter a combined (union) queryset, so wrapping it with the
scope's row filter raised a raw NotSupportedError: fail closed, but as an
unhandled 500 with ORM internals and no audit trail. It is now an
AskValidationError (matched_pattern="union-row-filter").
"""

import pytest
from django.db.models import Q

from django_ask_ai.context.scopes import ResolvedScope
from django_ask_ai.engine.executor import run_queryset_expression
from django_ask_ai.engine.validator import QuerysetValidator
from django_ask_ai.exceptions import AskValidationError
from django_ask_ai.models import AskLog
from django_ask_ai.testing import mock_llm

pytestmark = [pytest.mark.security, pytest.mark.django_db]

UNION = 'Order.objects.filter(status="paid").union(Order.objects.filter(status="shipped"))'


@pytest.fixture
def validator():
    from tests.testapp.models import Order

    return QuerysetValidator({"Order": Order}, {"status", "total"})


def _run(expr, validator, scope):
    result, _qs, _expr = run_queryset_expression(
        expr, validator, user=None, scope=scope, excluded_fields=set()
    )
    return result.payload


def _filtered():
    return ResolvedScope(name="t", schema="__all__", row_filter=lambda user: Q(total__gt=0))


def test_union_under_row_filter_raises_validation_error(validator, shop_data):
    with pytest.raises(AskValidationError):
        _run(UNION, validator, _filtered())


def test_union_refusal_has_its_own_pattern(validator, shop_data):
    with pytest.raises(AskValidationError) as exc:
        _run(UNION, validator, _filtered())
    assert exc.value.matched_pattern == "union-row-filter"


def test_union_refusal_message_is_plain(validator, shop_data):
    with pytest.raises(AskValidationError) as exc:
        _run(UNION, validator, _filtered())
    message = exc.value.user_message
    assert "union" in message.lower() or "combine" in message.lower()
    assert "NotSupported" not in message and "filter()" not in message


def test_union_with_terminal_count_is_refused(validator, shop_data):
    with pytest.raises(AskValidationError):
        _run(UNION + ".count()", validator, _filtered())


def test_union_refusal_is_audited(customer_user, shop_data):
    from tests.testapp.models import Order

    with mock_llm(returns=[{"type": "queryset_expr", "value": UNION}]):
        result = Order.objects.ask("show my paid and shipped orders", user=customer_user)
    assert result.blocked
    log = AskLog.objects.get(pk=result.audit_id)
    assert log.blocked
    assert log.error_class == "AskValidationError"


def test_union_without_row_filter_still_works(validator, shop_data):
    scope = ResolvedScope(name="t", schema="__all__")
    rows = _run(UNION, validator, scope)
    assert sorted(row["status"] for row in rows) == ["paid", "shipped"]
