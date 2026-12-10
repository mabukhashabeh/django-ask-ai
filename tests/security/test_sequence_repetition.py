"""Sequence repetition in a literal must be refused before evaluation.

The validator allows ``*`` so that arithmetic expressions such as
``F("total") * 2`` work. The same operator applied to a string, list or
tuple literal repeats it, and Python builds the result in the application
process before Django sees it:

    Order.objects.filter(status="a" * 100_000_000)   # ~100 MB string
    Order.objects.filter(status__in=["a"] * 10**8)    # ~800 MB list

No legitimate question needs a repeated literal, so the validator refuses
``*`` whenever either operand is (or builds) a string, list or tuple
(``matched_pattern="sequence-repetition"``). Numeric and expression
arithmetic is unchanged.
"""

import pytest

from django_ask_ai.engine.validator import QuerysetValidator
from django_ask_ai.exceptions import AskValidationError

pytestmark = [pytest.mark.security]

PATHS = {"status", "total", "created_at", "customer", "customer__name"}


@pytest.fixture
def validator():
    from tests.testapp.models import Customer, Order

    return QuerysetValidator({"Order": Order, "Customer": Customer}, PATHS)


@pytest.mark.parametrize(
    "expr",
    [
        "Order.objects.filter(status='a' * 100000000)",
        "Order.objects.filter(status=100000000 * 'a')",
        "Order.objects.filter(status__in=['a'] * 100000000)",
        "Order.objects.filter(status__in=('a',) * 100000000)",
        "Order.objects.filter(status=('a' * 10000) * 10000)",
        "Order.objects.filter(status=('a' + 'b') * 100000000)",
        "Order.objects.annotate(x=Value('a' * 100000000)).values('status')",
        "Order.objects.filter(status__in=[] * 3)",
        "Order.objects.filter(status='a' * True)",
    ],
)
def test_sequence_repetition_is_refused(validator, expr):
    with pytest.raises(AskValidationError) as exc:
        validator.validate(expr)
    assert exc.value.matched_pattern == "sequence-repetition"


@pytest.mark.parametrize(
    "expr",
    [
        "Order.objects.annotate(double=F('total') * 2).values('double')",
        "Order.objects.aggregate(x=Sum('total') * 2)",
        "Order.objects.filter(total__gt=2 * 50)",
        "Order.objects.filter(total__gt=Value(2) * F('total'))",
        "Order.objects.filter(status='pa' + 'id')",
        "Order.objects.filter(status__in=['paid', 'pending'])",
    ],
)
def test_numeric_and_expression_arithmetic_still_allowed(validator, expr):
    validator.validate(expr)


def test_execute_value_refuses_repetition_too(validator):
    # the executor re-evaluates terminal-call arguments through execute_value
    with pytest.raises(AskValidationError) as exc:
        validator.execute_value("'a' * 100000000")
    assert exc.value.matched_pattern == "sequence-repetition"
