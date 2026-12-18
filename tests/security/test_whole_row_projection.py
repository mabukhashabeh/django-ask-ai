"""values() / values_list() without field names must not return hidden columns.

A bare ``values_list()`` returns every concrete column as a positional tuple,
and ``values().first()`` returns one dict that is not a QuerySet. Neither shape
went through the excluded-field stripping, so a field listed in ``ask_exclude``
(``Order.internal_margin``) reached the answer. The validator now requires the
fields to be named, so each one passes the normal lookup-path check.
"""

import pytest

from django_ask_ai.context.scopes import ResolvedScope
from django_ask_ai.engine.executor import run_queryset_expression
from django_ask_ai.engine.validator import QuerysetValidator
from django_ask_ai.exceptions import AskValidationError

pytestmark = [pytest.mark.security, pytest.mark.django_db]

PATHS = {"status", "total", "created_at", "customer", "customer__name"}
EXCLUDED = {"internal_margin"}


@pytest.fixture
def validator():
    from tests.testapp.models import Customer, Order

    return QuerysetValidator({"Order": Order, "Customer": Customer}, PATHS)


def _run(expr, validator):
    result, _qs, _expr = run_queryset_expression(
        expr,
        validator,
        user=None,
        scope=ResolvedScope(name="t", schema="__all__"),
        excluded_fields=EXCLUDED,
    )
    return result


@pytest.mark.parametrize(
    "expr",
    [
        "Order.objects.values()",
        "Order.objects.values_list()",
        "Order.objects.values_list(flat=True)",
        "Order.objects.values_list(named=True)",
        "Order.objects.values().first()",
        "Order.objects.values_list()[:2]",
        "Order.objects.filter(status='paid').values().last()",
        "Customer.objects.values()",
    ],
)
def test_field_less_projection_is_refused(validator, shop_data, expr):
    with pytest.raises(AskValidationError) as exc:
        _run(expr, validator)
    assert exc.value.matched_pattern == "whole-row"


@pytest.mark.parametrize(
    "expr",
    [
        "Order.objects.values('status', 'total')",
        "Order.objects.values_list('status', flat=True)",
        "Order.objects.values('customer__name').first()",
    ],
)
def test_named_projection_still_works(validator, shop_data, expr):
    result = _run(expr, validator)
    assert "internal_margin" not in repr(result.payload)
