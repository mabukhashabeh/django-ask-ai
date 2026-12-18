"""django_ask_ai.object_permissions.guardian_filter with django-guardian.

Skipped when django-guardian is not installed (pip install "django-ask-ai[guardian]").
"""

import pytest
from django.test import override_settings

from django_ask_ai.context.scopes import ResolvedScope
from django_ask_ai.engine.executor import run_queryset_expression
from django_ask_ai.engine.validator import QuerysetValidator

guardian_shortcuts = pytest.importorskip("guardian.shortcuts")

pytestmark = [pytest.mark.security, pytest.mark.django_db]

SETTINGS = {
    "BACKENDS": {"default": {"PROVIDER": "deterministic", "MODEL": "m"}},
    "REQUIRE_VIEW_PERMISSION": False,
    "OBJECT_PERMISSIONS": {
        "models": ["testapp.Customer"],
        "filter": "django_ask_ai.object_permissions.guardian_filter",
    },
}


def _count(user):
    from tests.testapp.models import Customer, Order

    validator = QuerysetValidator({"Customer": Customer, "Order": Order}, {"name", "country"})
    scope = ResolvedScope(name="t", schema="__all__")
    with override_settings(ASK_AI=SETTINGS):
        result, _qs, _expr = run_queryset_expression(
            "Customer.objects.count()", validator, user=user, scope=scope, excluded_fields=set()
        )
    return result.payload


def test_object_grant_limits_rows(django_user_model, shop_data):
    from tests.testapp.models import Customer

    user = django_user_model.objects.create_user("agent", password="pw")
    assert _count(user) == 0
    guardian_shortcuts.assign_perm("testapp.view_customer", user, Customer.objects.get(name="Bob"))
    assert _count(user) == 1


def test_model_wide_permission_sees_all_rows(django_user_model, shop_data):
    from django.contrib.auth.models import Permission

    user = django_user_model.objects.create_user("manager", password="pw")
    user.user_permissions.add(Permission.objects.get(codename="view_customer"))
    user = django_user_model.objects.get(pk=user.pk)
    assert _count(user) == 2
