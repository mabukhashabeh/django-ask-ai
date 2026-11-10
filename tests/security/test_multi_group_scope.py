"""Users in more than one scoped Group get an explicit scope, never a guess.

resolve_scope_for_user used to take the first matching Group alphabetically,
so adding a user to a second Group could silently widen (or narrow) what they
see. An ambiguous match now raises AskScopeError unless
ASK_AI["SCOPE_PRIORITY"] names the winner.
"""

import pytest
from django.test import override_settings

from django_ask_ai.conf import ask_settings
from django_ask_ai.context.scopes import resolve_scope_for_user
from django_ask_ai.exceptions import AskConfigError, AskScopeError

pytestmark = [pytest.mark.security, pytest.mark.django_db]


def _settings(**extra):
    from django.conf import settings

    return dict(settings.ASK_AI, **extra)


@pytest.fixture
def make_user(django_user_model):
    from django.contrib.auth.models import Group

    def make(*groups):
        user = django_user_model.objects.create_user("multi", password="pw")
        for name in groups:
            user.groups.add(Group.objects.get_or_create(name=name)[0])
        return user

    return make


def test_single_matching_group(make_user):
    assert resolve_scope_for_user(make_user("support")).name == "support"


def test_two_matching_groups_without_priority_is_refused(make_user):
    with pytest.raises(AskScopeError):
        resolve_scope_for_user(make_user("customer", "support"))


def test_ambiguity_error_names_the_groups(make_user):
    with pytest.raises(AskScopeError) as exc:
        resolve_scope_for_user(make_user("customer", "support"))
    assert "customer" in str(exc.value) and "support" in str(exc.value)
    assert "SCOPE_PRIORITY" in str(exc.value)


def test_priority_picks_the_winner_not_the_alphabet(make_user):
    user = make_user("customer", "support")
    with override_settings(ASK_AI=_settings(SCOPE_PRIORITY=["support", "customer"])):
        assert resolve_scope_for_user(user).name == "support"


def test_priority_order_is_respected(make_user):
    user = make_user("customer", "support")
    with override_settings(ASK_AI=_settings(SCOPE_PRIORITY=["customer", "support"])):
        assert resolve_scope_for_user(user).name == "customer"


def test_partial_priority_listed_scope_wins(make_user):
    user = make_user("customer", "support")
    with override_settings(ASK_AI=_settings(SCOPE_PRIORITY=["support"])):
        assert resolve_scope_for_user(user).name == "support"


def test_groups_without_a_scope_are_ignored(make_user):
    assert resolve_scope_for_user(make_user("marketing", "support")).name == "support"


def test_superuser_without_group_still_gets_default(superuser):
    assert resolve_scope_for_user(superuser).name == "default"


def test_priority_with_unknown_scope_fails_at_startup():
    with override_settings(ASK_AI=_settings(SCOPE_PRIORITY=["suport"])):
        with pytest.raises(AskConfigError, match="unknown scope 'suport'"):
            ask_settings.validate()


def test_priority_must_be_a_list_of_names():
    with override_settings(ASK_AI=_settings(SCOPE_PRIORITY="support")):
        with pytest.raises(AskConfigError, match="must be a list"):
            ask_settings.validate()
