"""ASK_AI["REQUIRE_VIEW_PERMISSION"] is on by default.

A project that never mentions the setting gets Django's view permissions
checked for every model a generated query touches, and models the user may
not view are hidden from the schema. Projects can still opt out with
``REQUIRE_VIEW_PERMISSION: False``.
"""

import pytest
from django.contrib.auth.models import Permission
from django.test import override_settings

from django_ask_ai.conf import ask_settings
from django_ask_ai.context.scopes import ResolvedScope, resolve_scope_for_user
from django_ask_ai.engine.executor import run_queryset_expression
from django_ask_ai.engine.validator import QuerysetValidator
from django_ask_ai.exceptions import AskScopeError

pytestmark = [pytest.mark.security, pytest.mark.django_db]

PATHS = {"status", "total", "customer", "customer__country", "country", "orders"}

# The setting is NOT given here: these tests are about the default.
DEFAULTS = {"BACKENDS": {"default": {"PROVIDER": "deterministic", "MODEL": "m"}}}
OPT_OUT = {**DEFAULTS, "REQUIRE_VIEW_PERMISSION": False}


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


def test_setting_defaults_to_true():
    with override_settings(ASK_AI=DEFAULTS):
        assert ask_settings.REQUIRE_VIEW_PERMISSION is True


def test_user_without_view_permission_refused_by_default(validator, django_user_model, shop_data):
    user = _user_with(django_user_model)
    with override_settings(ASK_AI=DEFAULTS):
        with pytest.raises(AskScopeError) as exc:
            _run("Order.objects.count()", validator, user)
    assert type(exc.value).__name__ == "AskPermissionError"
    assert "testapp.Order" in str(exc.value)


def test_user_with_view_permission_answered_by_default(validator, django_user_model, shop_data):
    user = _user_with(django_user_model, "view_order")
    with override_settings(ASK_AI=DEFAULTS):
        assert _run("Order.objects.count()", validator, user) == 4


def test_scope_binds_user_by_default(django_user_model):
    user = django_user_model.objects.create_superuser("root", password="pw")
    with override_settings(ASK_AI=DEFAULTS):
        scope = resolve_scope_for_user(user)
    assert scope.permission_user == user


def test_explicit_opt_out_keeps_old_behaviour(validator, django_user_model, shop_data):
    user = _user_with(django_user_model)
    with override_settings(ASK_AI=OPT_OUT):
        assert _run("Order.objects.count()", validator, user) == 4
        root = django_user_model.objects.create_superuser("root", password="pw")
        assert resolve_scope_for_user(root, override="default").permission_user is None
