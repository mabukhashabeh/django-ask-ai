"""A scope override cannot replace a signed-in user's own scope.

``scope=`` (``ask(question, user=..., scope=...)``, ``Model.objects.ask``)
used to win over the user's Groups: a user in the "customer" Group (Order
only, own rows) asking with ``scope="default"`` got every row and every
model. An override is for trusted calls without a user (shell, schedules,
``ask_eval``). With a signed-in user it is accepted only when it names the
scope the user already has; anything else is refused with AskScopeError.
"""

import pytest
from django.contrib.auth.models import Permission

from django_ask_ai import ask
from django_ask_ai.context.scopes import resolve_scope_for_user
from django_ask_ai.exceptions import AskScopeError
from django_ask_ai.models import AskLog
from django_ask_ai.testing import mock_llm

pytestmark = [pytest.mark.security, pytest.mark.django_db]

OWN_TOTALS = {"type": "queryset_expr", "value": "Order.objects.values_list('total', flat=True)"}


@pytest.fixture
def alice(customer_user, shop_data):
    """customer1: scope "customer" (Order only, own rows), linked to Alice."""
    from tests.testapp.models import Customer

    Customer.objects.filter(name="Alice").update(user=customer_user)
    customer_user.user_permissions.add(Permission.objects.get(codename="view_order"))
    return type(customer_user).objects.get(pk=customer_user.pk)


@pytest.mark.parametrize("override", ["default", "support", "onboarding"])
def test_signed_in_user_cannot_switch_scope(alice, override):
    with pytest.raises(AskScopeError):
        resolve_scope_for_user(alice, override=override)


def test_override_naming_the_users_own_scope_is_accepted(alice):
    scope = resolve_scope_for_user(alice, override="customer")
    assert scope.name == "customer"
    assert scope.row_filter is not None


def test_unknown_override_with_user_is_refused(alice):
    with pytest.raises(AskScopeError):
        resolve_scope_for_user(alice, override="nope")


def test_superuser_keeps_default_and_cannot_switch(superuser):
    assert resolve_scope_for_user(superuser, override="default").name == "default"
    with pytest.raises(AskScopeError):
        resolve_scope_for_user(superuser, override="customer")


def test_no_user_override_still_works():
    assert resolve_scope_for_user(None, override="support").name == "support"


def test_ask_with_scope_override_does_not_drop_row_filter(alice):
    with mock_llm(returns=[OWN_TOTALS, "Order totals."]):
        result = ask("list order totals", user=alice, scope="default")
    public = result.to_public_dict()
    assert public["blocked"] is True, public
    assert public.get("receipt") is None
    log = AskLog.objects.latest("pk")
    assert (log.user_id, log.blocked) == (alice.pk, True)


def test_queryset_ask_with_scope_override_is_refused(alice):
    from tests.testapp.models import Order

    with mock_llm(returns=[OWN_TOTALS, "Order totals."]):
        result = Order.objects.ask("list order totals", user=alice, scope="default")
    assert result.to_public_dict()["blocked"] is True


def test_matching_override_keeps_row_filter(alice):
    with mock_llm(returns=[OWN_TOTALS, "Your order totals."]):
        result = ask("list my order totals", user=alice, scope="customer")
    receipt = result.to_public_dict()["receipt"]
    assert receipt["scope"] == "customer"
    assert receipt["row_filter"] is True
    assert receipt["row_count"] == 2
