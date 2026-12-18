"""ASK_AI["REQUIRE_VIEW_PERMISSION"] (on by default): Django view permissions per model.

With the setting on, every model a generated expression touches (the root
model, any nested queryset, and every model reached through a relation hop
in a lookup path) needs ``user.has_perm("<app>.view_<model>")``. Missing
permissions raise AskPermissionError (an AskScopeError) naming the models.
"""

import pytest
from django.contrib.auth.models import Permission
from django.test import override_settings

from django_ask_ai.context.scopes import ResolvedScope
from django_ask_ai.engine.executor import run_queryset_expression
from django_ask_ai.engine.validator import QuerysetValidator
from django_ask_ai.exceptions import AskScopeError
from django_ask_ai.models import AskLog
from django_ask_ai.testing import mock_llm

pytestmark = [pytest.mark.security, pytest.mark.django_db]

PATHS = {"status", "total", "customer", "customer__country", "country", "orders"}

ON = {
    "BACKENDS": {"default": {"PROVIDER": "deterministic", "MODEL": "m"}},
    "REQUIRE_VIEW_PERMISSION": True,
}


@pytest.fixture
def validator():
    from tests.testapp.models import Customer, Order

    return QuerysetValidator({"Order": Order, "Customer": Customer}, PATHS)


def _user_with(django_user_model, *codenames):
    user = django_user_model.objects.create_user("viewer", password="pw")
    for codename in codenames:
        user.user_permissions.add(Permission.objects.get(codename=codename))
    return django_user_model.objects.get(pk=user.pk)  # fresh permission cache


def _run(expr, validator, user):
    scope = ResolvedScope(name="t", schema="__all__")
    result, _qs, _expr = run_queryset_expression(
        expr, validator, user=user, scope=scope, excluded_fields=set()
    )
    return result.payload


def test_opt_out_skips_the_check(validator, django_user_model, shop_data):
    # no view permissions at all, setting explicitly False: answered as before
    user = _user_with(django_user_model)
    with override_settings(ASK_AI={**ON, "REQUIRE_VIEW_PERMISSION": False}):
        assert _run("Order.objects.count()", validator, user) == 4


def test_root_model_requires_view_permission(validator, django_user_model, shop_data):
    user = _user_with(django_user_model)
    with override_settings(ASK_AI=ON):
        with pytest.raises(AskScopeError) as exc:
            _run("Order.objects.count()", validator, user)
    assert type(exc.value).__name__ == "AskPermissionError"
    assert "testapp.Order" in str(exc.value)


def test_view_permission_granted_answers(validator, django_user_model, shop_data):
    user = _user_with(django_user_model, "view_order")
    with override_settings(ASK_AI=ON):
        assert _run('Order.objects.filter(status="paid").count()', validator, user) == 1


def test_nested_queryset_model_requires_permission(validator, django_user_model, shop_data):
    user = _user_with(django_user_model, "view_order")
    expr = 'Order.objects.filter(customer__in=Customer.objects.filter(country="Jordan")).count()'
    with override_settings(ASK_AI=ON):
        with pytest.raises(AskScopeError) as exc:
            _run(expr, validator, user)
    assert "testapp.Customer" in str(exc.value)
    assert "testapp.Order" not in str(exc.value)


def test_relation_hop_requires_permission(validator, django_user_model, shop_data):
    user = _user_with(django_user_model, "view_order")
    with override_settings(ASK_AI=ON):
        with pytest.raises(AskScopeError) as exc:
            _run('Order.objects.filter(customer__country="Jordan").count()', validator, user)
    assert "testapp.Customer" in str(exc.value)


def test_permission_error_is_a_scope_error():
    from django_ask_ai import exceptions

    assert issubclass(exceptions.AskPermissionError, AskScopeError)


def test_refusal_is_audited_with_missing_models(django_user_model, shop_data):
    from django.contrib.auth.models import Group

    from tests.testapp.models import Order

    user = _user_with(django_user_model)
    user.groups.add(Group.objects.get_or_create(name="support")[0])
    on = dict(ON, SCOPES={"support": {"schema": ["testapp.Order"]}})
    with override_settings(ASK_AI=on):
        with mock_llm(returns=[{"type": "queryset_expr", "value": "Order.objects.count()"}]):
            result = Order.objects.ask("how many orders are there?", user=user)
    assert result.blocked
    log = AskLog.objects.get(pk=result.audit_id)
    # Order is hidden from the user's schema, so the request is refused at
    # routing, before the LLM sees any model (test_view_permission_schema.py).
    # The executor-level AskPermissionError is covered by the tests above.
    assert log.error_class == "AskRoutingError"
    assert "testapp.Order" not in log.error_detail


def test_superuser_passes(validator, django_user_model, shop_data):
    admin = django_user_model.objects.create_superuser("root", password="pw")
    with override_settings(ASK_AI=ON):
        expr = 'Order.objects.filter(customer__country="Jordan").count()'
        assert _run(expr, validator, admin) == 2


def test_trusted_call_without_user_is_not_checked(validator, shop_data):
    with override_settings(ASK_AI=ON):
        assert _run("Order.objects.count()", validator, None) == 4


def test_setting_must_be_boolean():
    from django_ask_ai.conf import ask_settings
    from django_ask_ai.exceptions import AskConfigError

    with override_settings(ASK_AI=dict(ON, REQUIRE_VIEW_PERMISSION="yes")):
        with pytest.raises(AskConfigError, match="REQUIRE_VIEW_PERMISSION"):
            ask_settings.validate()
