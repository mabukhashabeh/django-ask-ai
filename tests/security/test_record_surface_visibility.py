"""Record surfaces hide what the query surfaces hide.

``instance.ask_about()`` puts one record into the prompt and
``explain_record()`` (admin "Explain" button, ``ask_explain_record``) sends
one record to the format model. Both stripped PII and scope excludes, but a
foreign key was rendered with the related object's ``str()``: an Order shown
to a user without ``view_customer`` still carried ``customer = <Customer:
Bob>``, a value the same user is refused through ``ask()``. Reverse relation
counts to hidden models were included too, and ``explain_record`` fell back
to "no scope excludes" when scope resolution failed.

Now a relation whose target model the user's scope cannot see is left out of
both surfaces, a record of a model the scope cannot see is not described at
all, and a scope error refuses instead of widening what is shown.
"""

import pytest

from django_ask_ai.engine.explain_record import (
    RECORD_REFUSAL,
    assemble_record_facts,
    explain_record,
)
from django_ask_ai.engine.record_visibility import (
    hidden_record_fields,
    record_model_visible,
)
from django_ask_ai.testing import mock_llm

pytestmark = [pytest.mark.security, pytest.mark.django_db]


def _user_with(django_user_model, username, *codenames, group="support"):
    from django.contrib.auth.models import Group, Permission

    user = django_user_model.objects.create_user(username, password="pw")
    grp, _ = Group.objects.get_or_create(name=group)
    grp.permissions.add(
        *Permission.objects.filter(content_type__app_label="testapp", codename__in=codenames)
    )
    user.groups.add(grp)
    return user


@pytest.fixture
def order_only_user(django_user_model):
    return _user_with(django_user_model, "orders_only", "view_order")


@pytest.fixture
def customer_only_user(django_user_model):
    return _user_with(django_user_model, "customers_only", "view_customer")


def _shipped_order():
    from tests.testapp.models import Order

    return Order.objects.get(status="shipped")


# -- ask_about: the record rendered into the prompt -------------------------


def _record_prompt(instance, user):
    with mock_llm(returns=[{"type": "prose_answer", "value": "ok"}] * 3) as provider:
        instance.ask_about("tell me about this order", user=user)
    return "\n".join(user_text for _system, user_text in provider.seen_prompts)


def test_ask_about_omits_relation_to_model_user_cannot_view(order_only_user, shop_data):
    prompt = _record_prompt(_shipped_order(), order_only_user)
    assert "The record in question" in prompt
    assert "status = 'shipped'" in prompt
    assert "Bob" not in prompt
    assert "customer =" not in prompt


def test_ask_about_keeps_relation_user_can_view(support_user, shop_data):
    prompt = _record_prompt(_shipped_order(), support_user)
    assert "customer = <Customer: Bob>" in prompt


def test_ask_about_renders_nothing_for_model_user_cannot_view(customer_only_user, shop_data):
    prompt = _record_prompt(_shipped_order(), customer_only_user)
    assert "The record in question" not in prompt
    assert "shipped" not in prompt


# -- explain_record ---------------------------------------------------------


def _explain(instance, user):
    # the format model answers with JSON, so explain_record falls back to the
    # deterministic fact list and the test sees exactly what was assembled
    with mock_llm(returns="{}") as provider:
        text = explain_record(instance, user=user)
    sent = "\n".join(user_text for _system, user_text in provider.seen_prompts)
    return text, sent


def test_explain_record_omits_relation_to_model_user_cannot_view(order_only_user, shop_data):
    text, sent = _explain(_shipped_order(), order_only_user)
    assert "status: shipped" in text
    assert "Bob" not in text
    assert "Bob" not in sent
    assert "customer" not in text


def test_explain_record_keeps_relation_user_can_view(support_user, shop_data):
    text, _sent = _explain(_shipped_order(), support_user)
    assert "customer: Bob" in text


def test_explain_record_refuses_model_user_cannot_view(customer_only_user, shop_data):
    text, sent = _explain(_shipped_order(), customer_only_user)
    assert text == RECORD_REFUSAL
    assert sent == ""


def test_explain_record_refuses_when_scope_cannot_be_resolved(
    django_user_model, settings, shop_data
):
    # two groups match two scopes and SCOPE_PRIORITY does not decide:
    # resolution raises AskScopeError, which must not mean "no excludes"
    from django.contrib.auth.models import Group

    from tests.conftest import grant_testapp_view_permissions

    user = django_user_model.objects.create_user("two_groups", password="pw")
    for name in ("support", "customer"):
        group, _ = Group.objects.get_or_create(name=name)
        grant_testapp_view_permissions(group)
        user.groups.add(group)
    text, sent = _explain(_shipped_order(), user)
    assert text == RECORD_REFUSAL
    assert sent == ""


def test_reverse_relation_counts_skip_hidden_models(order_only_user, shop_data):
    from django_ask_ai.context.scopes import resolve_scope_for_user
    from tests.testapp.models import Customer

    bob = Customer.objects.get(name="Bob")
    resolved = resolve_scope_for_user(_user_with_customer_view(order_only_user))
    facts = assemble_record_facts(bob, excluded_fields=hidden_record_fields(bob, resolved))
    # Order is visible to this user, Post is not
    assert "orders" in facts["related_counts"]
    assert "posts" not in facts["related_counts"]


def _user_with_customer_view(user):
    from django.contrib.auth.models import Permission

    user.groups.first().permissions.add(
        Permission.objects.get(content_type__app_label="testapp", codename="view_customer")
    )
    # has_perm caches per user object; fetch a fresh one
    return type(user).objects.get(pk=user.pk)


# -- helpers ----------------------------------------------------------------


def test_record_model_visible_follows_scope_schema(shop_data):
    from django_ask_ai.context.scopes import ResolvedScope
    from tests.testapp.models import Payroll

    narrow = ResolvedScope(name="t", schema=["testapp.Order"])
    assert record_model_visible(_shipped_order(), narrow)
    assert not record_model_visible(Payroll(employee_name="x", salary=1), narrow)


def test_hidden_record_fields_include_scope_excludes_and_pii(shop_data):
    from django_ask_ai.context.scopes import ResolvedScope
    from tests.testapp.models import Customer

    scope = ResolvedScope(name="t", schema="__all__", exclude_paths={"customer__country"})
    hidden = hidden_record_fields(Customer.objects.first(), scope)
    assert {"country", "ssn", "phone", "email"} <= hidden
    assert "name" not in hidden
