"""ASK_AI["OBJECT_PERMISSIONS"]: per-object visibility from the project's own rules.

Model permissions (view_<model>) say whether a user may read a model at all.
Object permissions say *which rows*. With OBJECT_PERMISSIONS configured, every
``<Model>.objects`` of a listed model (root or nested) is passed through the
project's filter callable, for example django-guardian's
``get_objects_for_user``. Relation hops into a listed model that would read
its fields from another model are refused, because a join bypasses the filter.
"""

import pytest
from django.test import override_settings

from django_ask_ai.conf import ask_settings
from django_ask_ai.context.scopes import ResolvedScope
from django_ask_ai.engine.executor import run_queryset_expression
from django_ask_ai.engine.validator import QuerysetValidator
from django_ask_ai.exceptions import AskConfigError, AskValidationError
from django_ask_ai.models import AskLog
from django_ask_ai.testing import mock_llm

pytestmark = [pytest.mark.security, pytest.mark.django_db]

PATHS = {
    "status",
    "total",
    "customer",
    "customer__country",
    "customer__name",
    "customer__id",
    "name",
    "country",
    "orders",
    "orders__status",
    "orders__total",
}

BASE = {
    "BACKENDS": {"default": {"PROVIDER": "deterministic", "MODEL": "m"}},
    "REQUIRE_VIEW_PERMISSION": False,
}
GUARD_CUSTOMER = {
    **BASE,
    "OBJECT_PERMISSIONS": {
        "models": ["testapp.Customer"],
        "filter": "tests.testapp.object_filters.own_customers",
    },
}


@pytest.fixture
def validator():
    from tests.testapp.models import Customer, Order

    return QuerysetValidator({"Order": Order, "Customer": Customer}, PATHS)


@pytest.fixture
def alice_user(django_user_model, shop_data):
    from tests.testapp.models import Customer

    user = django_user_model.objects.create_user("alice", password="pw")
    Customer.objects.filter(name="Alice").update(user=user)
    return user


def _run(expr, validator, user):
    scope = ResolvedScope(name="t", schema="__all__")
    result, _qs, _expr = run_queryset_expression(
        expr, validator, user=user, scope=scope, excluded_fields=set()
    )
    return result.payload


def test_off_by_default_answers_every_row(validator, alice_user):
    with override_settings(ASK_AI=BASE):
        assert _run("Customer.objects.count()", validator, alice_user) == 2


def test_root_queryset_is_filtered(validator, alice_user):
    with override_settings(ASK_AI=GUARD_CUSTOMER):
        assert _run("Customer.objects.count()", validator, alice_user) == 1
        rows = _run('Customer.objects.values("name")', validator, alice_user)
    assert [r["name"] for r in rows] == ["Alice"]


def test_nested_queryset_is_filtered(validator, alice_user):
    # Bob's customer row is invisible, so his orders are not matched through it
    expr = 'Order.objects.filter(customer__in=Customer.objects.filter(country="Egypt")).count()'
    with override_settings(ASK_AI=GUARD_CUSTOMER):
        assert _run(expr, validator, alice_user) == 0


def test_unlisted_models_are_not_filtered(validator, alice_user):
    with override_settings(ASK_AI=GUARD_CUSTOMER):
        assert _run("Order.objects.count()", validator, alice_user) == 4


def test_call_without_user_is_not_filtered(validator, alice_user):
    # trusted in-process code (no user) behaves like the view-permission check
    with override_settings(ASK_AI=GUARD_CUSTOMER):
        assert _run("Customer.objects.count()", validator, None) == 2


def test_forward_fk_column_is_allowed(validator, alice_user):
    # customer / customer__id / customer__in read the FK column on the Order row
    with override_settings(ASK_AI=GUARD_CUSTOMER):
        assert (
            _run("Order.objects.filter(customer__isnull=False).count()", validator, alice_user) == 4
        )
        assert (
            _run('Order.objects.values("customer").distinct().count()', validator, alice_user) == 2
        )


@pytest.mark.parametrize(
    "expr",
    [
        # reading a field of the guarded model through a join
        'Order.objects.filter(customer__country="Egypt").count()',
        'Order.objects.values("customer__name")',
        'Order.objects.order_by("customer__name")',
        'Order.objects.aggregate(n=Count("customer__name"))',
    ],
)
def test_join_reading_guarded_fields_is_refused(validator, alice_user, expr):
    with override_settings(ASK_AI=GUARD_CUSTOMER):
        with pytest.raises(AskValidationError) as exc:
            _run(expr, validator, alice_user)
    assert exc.value.matched_pattern == "object-permission-join"
    assert "Customer" in str(exc.value)


@pytest.mark.parametrize(
    "expr",
    [
        'Customer.objects.filter(orders__status="paid").count()',
        'Customer.objects.annotate(n=Count("orders")).values("name", "n")',
    ],
)
def test_reverse_hop_into_guarded_model_is_refused(validator, alice_user, expr):
    guard_orders = {
        **BASE,
        "OBJECT_PERMISSIONS": {
            "models": ["testapp.Order"],
            "filter": "tests.testapp.object_filters.own_customers",
        },
    }
    with override_settings(ASK_AI=guard_orders):
        with pytest.raises(AskValidationError) as exc:
            _run(expr, validator, alice_user)
    assert exc.value.matched_pattern == "object-permission-join"


def test_filter_must_return_a_queryset(validator, alice_user):
    broken = {
        **BASE,
        "OBJECT_PERMISSIONS": {
            "models": ["testapp.Customer"],
            "filter": "tests.testapp.object_filters.not_a_queryset",
        },
    }
    with override_settings(ASK_AI=broken):
        with pytest.raises(AskConfigError):
            _run("Customer.objects.count()", validator, alice_user)


@pytest.mark.parametrize(
    "value, message",
    [
        ("yes", "must be a dict"),
        ({"models": ["testapp.Customer"]}, '"filter"'),
        ({"models": "testapp.Customer", "filter": "a.b"}, '"models"'),
        ({"models": ["testapp.Nope"], "filter": "a.b"}, "testapp.Nope"),
        ({"models": ["testapp.Customer"], "filter": "a.b", "extra": 1}, "extra"),
    ],
)
def test_settings_are_validated(value, message):
    with override_settings(ASK_AI={**BASE, "OBJECT_PERMISSIONS": value}):
        with pytest.raises(AskConfigError) as exc:
            ask_settings.validate()
    assert message in str(exc.value)


def test_refusal_is_audited_through_ask(superuser, shop_data):
    from tests.testapp.models import Customer

    guard_orders = {
        **BASE,
        "OBJECT_PERMISSIONS": {
            "models": ["testapp.Order"],
            "filter": "tests.testapp.object_filters.own_customers",
        },
    }
    expr = 'Customer.objects.filter(orders__status="paid").count()'
    with override_settings(ASK_AI=guard_orders):
        with mock_llm(returns=[{"type": "queryset_expr", "value": expr}]):
            result = Customer.objects.ask("how many customers have paid orders", user=superuser)
    assert result.blocked
    log = AskLog.objects.get(pk=result.audit_id)
    assert log.blocked
    assert log.error_class == "AskValidationError"
    assert "Order" in log.error_detail
    assert "object permissions" in log.error_detail
