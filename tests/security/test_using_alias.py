"""The model never chooses the database: ``.using()`` is refused, and the
executor still pins every queryset to ``ASK_AI["DATABASE_ALIAS"]``."""

import pytest

from django_ask_ai.conf import ask_settings
from django_ask_ai.context.scopes import ResolvedScope
from django_ask_ai.engine.executor import run_queryset_expression
from django_ask_ai.engine.validator import QuerysetValidator
from django_ask_ai.exceptions import AskValidationError

pytestmark = [pytest.mark.security, pytest.mark.django_db]

PATHS = {"id", "status", "total", "customer", "customer__country"}


@pytest.fixture
def validator():
    from tests.testapp.models import Customer, Order

    return QuerysetValidator({"Order": Order, "Customer": Customer}, PATHS)


def _run(expr, validator, **kw):
    return run_queryset_expression(
        expr,
        validator,
        user=None,
        scope=ResolvedScope(name="t", schema="__all__"),
        excluded_fields=set(),
        **kw,
    )


@pytest.mark.parametrize(
    "expr",
    [
        'Order.objects.using("other").count()',
        'Order.objects.filter(status="paid").using("other")[:5]',
        # the configured alias is refused too: the model has no reason to pick one
        'Order.objects.using("default").count()',
    ],
)
def test_root_using_is_refused(expr, validator):
    with pytest.raises(AskValidationError) as exc:
        validator.validate(expr)
    assert exc.value.matched_pattern == "using"


@pytest.mark.parametrize(
    "expr",
    [
        'Order.objects.filter(customer__in=Customer.objects.using("other")).count()',
        'Order.objects.filter(customer__in=Customer.objects.using("other").values("id")).count()',
    ],
)
def test_nested_using_is_refused_not_a_raw_error(expr, validator, shop_data):
    # before: Django raised a bare ValueError ("Subqueries aren't allowed
    # across different databases"), which is not an AskError
    with pytest.raises(AskValidationError) as exc:
        _run(expr, validator)
    assert exc.value.matched_pattern == "using"


def test_executor_pins_database_alias(validator, shop_data):
    _result, qs, _expr = _run('Order.objects.filter(status="paid")', validator, return_qs=True)
    assert qs.db == ask_settings.DATABASE_ALIAS
    assert qs.count() == 1


def test_using_refusal_is_audited(superuser, shop_data):
    from django_ask_ai.models import AskLog
    from django_ask_ai.testing import mock_llm
    from tests.testapp.models import Order

    expr = 'Order.objects.using("other").count()'
    with mock_llm(returns=[{"type": "queryset_expr", "value": expr}]):
        result = Order.objects.ask("how many orders are there", user=superuser)
    assert result.blocked
    log = AskLog.objects.get(pk=result.audit_id)
    assert log.blocked
    assert log.error_class == "AskValidationError"
