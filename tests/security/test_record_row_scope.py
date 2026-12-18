"""Record surfaces respect the row filter and object permissions.

``instance.ask_about()`` renders one record into the prompt and
``explain_record()`` sends one record to the format model. Both checked the
record's *model* against the user's scope, but not the record itself: a user
whose scope has ``row_filter`` (for example "only your own orders") or whose
model is listed under ``ASK_AI["OBJECT_PERMISSIONS"]`` could still have
another customer's order or customer row described, although ``ask()``
never returns that row for the same user.

Now the record must be inside the user's row-filtered, object-filtered
queryset; otherwise ``explain_record`` refuses and ``ask_about`` does not
render the record.
"""

import pytest
from django.test import override_settings

from django_ask_ai.context.scopes import resolve_scope_for_user
from django_ask_ai.engine.explain_record import RECORD_REFUSAL, explain_record
from django_ask_ai.engine.record_visibility import record_in_scope
from django_ask_ai.testing import mock_llm

pytestmark = [pytest.mark.security, pytest.mark.django_db]


@pytest.fixture
def alice_customer_user(customer_user, shop_data):
    """customer1 in the "customer" scope, linked to Alice's Customer row."""
    from tests.testapp.models import Customer

    Customer.objects.filter(name="Alice").update(user=customer_user)
    return customer_user


def _order(name, status):
    from tests.testapp.models import Order

    return Order.objects.get(customer__name=name, status=status)


def _record_prompt(instance, user):
    with mock_llm(returns=[{"type": "prose_answer", "value": "ok"}] * 3) as provider:
        instance.ask_about("tell me about this order", user=user)
    return "\n".join(user_text for _system, user_text in provider.seen_prompts)


# -- row filter --------------------------------------------------------------


def test_record_in_scope_follows_row_filter(alice_customer_user):
    resolved = resolve_scope_for_user(alice_customer_user)
    assert resolved.name == "customer"
    assert record_in_scope(_order("Alice", "paid"), resolved, alice_customer_user)
    assert not record_in_scope(_order("Bob", "shipped"), resolved, alice_customer_user)


def test_explain_record_refuses_row_outside_row_filter(alice_customer_user):
    with mock_llm(returns=[{"type": "prose_answer", "value": "Bob paid 200"}]):
        text = explain_record(_order("Bob", "shipped"), user=alice_customer_user)
    assert text == RECORD_REFUSAL


def test_explain_record_describes_own_row(alice_customer_user):
    with mock_llm(returns=[{"type": "prose_answer", "value": "Your paid order"}]):
        text = explain_record(_order("Alice", "paid"), user=alice_customer_user)
    assert text != RECORD_REFUSAL
    assert "paid" in text


def test_ask_about_does_not_render_row_outside_row_filter(alice_customer_user):
    prompt = _record_prompt(_order("Bob", "shipped"), alice_customer_user)
    assert "The record in question" not in prompt
    assert "status = 'shipped'" not in prompt


def test_ask_about_renders_own_row(alice_customer_user):
    prompt = _record_prompt(_order("Alice", "paid"), alice_customer_user)
    assert "The record in question" in prompt
    assert "status = 'paid'" in prompt


def test_unfiltered_scope_needs_no_row_check(support_user, shop_data):
    resolved = resolve_scope_for_user(support_user)
    assert resolved.row_filter is None
    assert record_in_scope(_order("Bob", "shipped"), resolved, support_user)


# -- object permissions --------------------------------------------------------

GUARD_CUSTOMER = {
    "BACKENDS": {"default": {"PROVIDER": "deterministic", "MODEL": "m"}},
    "REQUIRE_VIEW_PERMISSION": False,
    "SCOPES": {"support": {"schema": ["testapp.Order", "testapp.Customer"], "data": "full"}},
    "OBJECT_PERMISSIONS": {
        "models": ["testapp.Customer"],
        "filter": "tests.testapp.object_filters.own_customers",
    },
}


@pytest.fixture
def alice_user(django_user_model, shop_data):
    from django.contrib.auth.models import Group

    from tests.testapp.models import Customer

    user = django_user_model.objects.create_user("alice", password="pw")
    user.groups.add(Group.objects.get_or_create(name="support")[0])
    Customer.objects.filter(name="Alice").update(user=user)
    return user


def test_explain_record_refuses_object_outside_object_permissions(alice_user):
    from tests.testapp.models import Customer

    with override_settings(ASK_AI=GUARD_CUSTOMER):
        bob = Customer.objects.get(name="Bob")
        alice = Customer.objects.get(name="Alice")
        resolved = resolve_scope_for_user(alice_user)
        assert not record_in_scope(bob, resolved, alice_user)
        assert record_in_scope(alice, resolved, alice_user)
        with mock_llm(returns=[{"type": "prose_answer", "value": "Bob from Egypt"}]):
            assert explain_record(bob, user=alice_user) == RECORD_REFUSAL


def test_unsaved_record_is_not_in_a_filtered_scope(alice_customer_user):
    from tests.testapp.models import Order

    resolved = resolve_scope_for_user(alice_customer_user)
    assert not record_in_scope(Order(status="paid", total=1), resolved, alice_customer_user)
