"""django_ask_ai.object_permissions.backend_filter: row filters from auth backends.

A backend opts in by defining ``filter_queryset(user, perm, queryset)`` next to
``has_perm``. The adapter asks every backend in AUTHENTICATION_BACKENDS that
defines it and keeps a row if any backend allows it (the same OR rule Django
uses for ``has_perm``).
"""

import pytest
from django.test import override_settings

from django_ask_ai.context.scopes import ResolvedScope
from django_ask_ai.engine.executor import run_queryset_expression
from django_ask_ai.engine.validator import QuerysetValidator
from django_ask_ai.exceptions import AskConfigError

pytestmark = [pytest.mark.security, pytest.mark.django_db]

HERE = "tests.security.test_object_permissions_backends"
MODEL_BACKEND = "django.contrib.auth.backends.ModelBackend"

SETTINGS = {
    "BACKENDS": {"default": {"PROVIDER": "deterministic", "MODEL": "m"}},
    "REQUIRE_VIEW_PERMISSION": False,
    "OBJECT_PERMISSIONS": {
        "models": ["testapp.Customer"],
        "filter": "django_ask_ai.object_permissions.backend_filter",
    },
}

CALLS = []


class JordanBackend:
    """Grants rows of customers in Jordan, and records the perm it was asked for."""

    def authenticate(self, request, **credentials):
        return None

    def filter_queryset(self, user, perm, queryset):
        CALLS.append(perm)
        return queryset.filter(country="Jordan")


class EgyptBackend:
    def authenticate(self, request, **credentials):
        return None

    def filter_queryset(self, user, perm, queryset):
        return queryset.filter(country="Egypt")


class NothingBackend:
    def authenticate(self, request, **credentials):
        return None

    def filter_queryset(self, user, perm, queryset):
        return queryset.none()


class WrongModelBackend:
    def authenticate(self, request, **credentials):
        return None

    def filter_queryset(self, user, perm, queryset):
        from tests.testapp.models import Order

        return Order.objects.all()


def _names(user, backends):
    from tests.testapp.models import Customer, Order

    validator = QuerysetValidator({"Customer": Customer, "Order": Order}, {"name", "country"})
    scope = ResolvedScope(name="t", schema="__all__")
    with override_settings(ASK_AI=SETTINGS, AUTHENTICATION_BACKENDS=backends):
        result, _qs, _expr = run_queryset_expression(
            "Customer.objects.order_by('name').values_list('name', flat=True)",
            validator,
            user=user,
            scope=scope,
            excluded_fields=set(),
        )
    return [row if isinstance(row, str) else row[0] for row in result.payload]


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user("agent", password="pw")


def test_one_backend_filters_rows(user, shop_data):
    CALLS.clear()
    assert _names(user, [MODEL_BACKEND, f"{HERE}.JordanBackend"]) == ["Alice"]
    assert CALLS == ["testapp.view_customer"]


def test_rows_from_any_backend_are_kept(user, shop_data):
    backends = [f"{HERE}.JordanBackend", f"{HERE}.EgyptBackend", f"{HERE}.NothingBackend"]
    assert _names(user, backends) == ["Alice", "Bob"]


def test_backend_that_allows_nothing_hides_all_rows(user, shop_data):
    assert _names(user, [MODEL_BACKEND, f"{HERE}.NothingBackend"]) == []


def test_no_backend_defines_filter_queryset_is_a_config_error(user, shop_data):
    with pytest.raises(AskConfigError, match="filter_queryset"):
        _names(user, [MODEL_BACKEND])


def test_inactive_user_sees_no_rows(user, shop_data):
    user.is_active = False
    user.save()
    assert _names(user, [f"{HERE}.JordanBackend"]) == []


def test_active_superuser_sees_all_rows(django_user_model, shop_data):
    admin = django_user_model.objects.create_superuser("root", password="pw")
    assert _names(admin, [f"{HERE}.NothingBackend"]) == ["Alice", "Bob"]


def test_backend_returning_another_model_is_a_config_error(user, shop_data):
    with pytest.raises(AskConfigError):
        _names(user, [f"{HERE}.WrongModelBackend"])
