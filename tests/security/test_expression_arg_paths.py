"""Field names hidden inside expression arguments are lookup paths too.

``Concat``, ``Coalesce`` and ``Cast`` read a plain string argument as a field
reference (``Coalesce("email", "name")`` means ``Coalesce(F("email"),
F("name"))``), and ``Q()``/``filter()``/``exclude()`` accept ``(lookup,
value)`` tuples as positional children. The validator checked neither, so an
excluded or PII field (here ``Customer.email``, matched by PII_FIELD_NAMES)
could be returned through an annotation or probed through a tuple lookup.
"""

import pytest

from django_ask_ai.engine.validator import QuerysetValidator
from django_ask_ai.exceptions import AskValidationError

pytestmark = [pytest.mark.security, pytest.mark.django_db]

# Customer.email and Order.internal_margin are not in the allowlist
PATHS = {"id", "name", "country", "status", "total", "customer", "customer__name"}


@pytest.fixture
def validator():
    from tests.testapp.models import Customer, Order

    return QuerysetValidator({"Customer": Customer, "Order": Order}, PATHS)


@pytest.mark.parametrize(
    "expr",
    [
        "Customer.objects.annotate(e=Coalesce('email', 'name')).values('e')",
        "Customer.objects.annotate(e=Concat('email', 'email')).values('e')",
        "Customer.objects.annotate(e=Concat('name', Value(' '), 'email')).values('e')",
        "Customer.objects.annotate(e=Cast('email', 'text')).values('e')",
        "Order.objects.annotate(e=Coalesce('customer__email', 'status')).values('e')",
        "Order.objects.aggregate(m=Sum(Coalesce('internal_margin', 0)))",
        "Customer.objects.order_by(Coalesce('email', 'name')).values('name')[:1]",
    ],
)
def test_hidden_field_in_expression_argument_refused(expr, validator):
    with pytest.raises(AskValidationError) as exc:
        validator.validate(expr)
    assert "email" in str(exc.value) or "internal_margin" in str(exc.value)


@pytest.mark.parametrize(
    "expr",
    [
        "Customer.objects.filter(Q(('email__startswith', 'a'))).count()",
        "Customer.objects.filter(('email__startswith', 'a')).count()",
        "Customer.objects.exclude(('email__startswith', 'a')).count()",
        "Customer.objects.filter(Q(('name', 'Alice')) | Q(country='Jordan')).count()",
        "Customer.objects.filter(Q(['email__startswith', 'a'])).count()",
    ],
)
def test_tuple_lookups_refused(expr, validator):
    with pytest.raises(AskValidationError) as exc:
        validator.validate(expr)
    assert exc.value.matched_pattern == "tuple-lookup"


@pytest.mark.parametrize(
    "expr",
    [
        "Customer.objects.annotate(label=Concat('name', Value(' / '), 'country')).values('label')",
        "Order.objects.annotate(n=Coalesce('customer__name', Value('-'))).values('n')",
        "Order.objects.aggregate(s=Sum(Coalesce('total', 0)))",
        "Customer.objects.filter(Q(name='Alice') | Q(country='Jordan')).count()",
    ],
)
def test_visible_fields_still_work(expr, validator):
    validator.validate(expr)


def test_policy_fields_checked_inside_coalesce():
    """condition-only / aggregate-only apply to these arguments as well."""
    from tests.testapp.models import Order

    v = QuerysetValidator(
        {"Order": Order}, {"id", "status", "total"}, condition_only={"status"}
    )
    with pytest.raises(AskValidationError) as exc:
        v.validate("Order.objects.annotate(s=Coalesce('status', Value(''))).values('s')")
    assert exc.value.matched_pattern == "condition-only"


# -- end to end ------------------------------------------------------------------


@pytest.mark.parametrize(
    "expr",
    [
        "Customer.objects.annotate(e=Coalesce('email', 'name')).values('e')",
        "Customer.objects.filter(Q(('email__startswith', 'alice'))).count()",
    ],
)
def test_pii_never_reaches_the_answer_and_refusal_is_audited(expr, superuser, shop_data):
    from django_ask_ai.models import AskLog
    from django_ask_ai.testing import mock_llm
    from tests.testapp.models import Customer

    with mock_llm(returns=[{"type": "queryset_expr", "value": expr}]):
        result = Customer.objects.ask("who are the customers", user=superuser)
    assert result.blocked, result.answer
    assert "alice@example.com" not in str(result.payload)
    assert "alice@example.com" not in str(result.answer)
    log = AskLog.objects.get(pk=result.audit_id)
    assert log.blocked
    assert log.error_class == "AskValidationError"
