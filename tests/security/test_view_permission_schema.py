"""REQUIRE_VIEW_PERMISSION also filters what the model and the user are shown.

The executor already refuses a query that touches a model the user may not
view. Before this change the schema sent to the LLM, the capabilities
payload ("topics") and routing errors still listed those models and their
relations, so their names and fields leaked even though no rows did.
"""

import pytest
from django.conf import settings
from django.contrib.auth.models import Group, Permission
from django.test import override_settings

from django_ask_ai.context.scopes import resolve_scope_for_user
from django_ask_ai.surfaces.capabilities import build_capabilities

pytestmark = [pytest.mark.security, pytest.mark.django_db]

ON = {**settings.ASK_AI, "REQUIRE_VIEW_PERMISSION": True}

SUPPORT_MODELS = {"testapp.Order", "testapp.Shipment", "testapp.Customer"}


def _support_user(django_user_model, *codenames, name="agent"):
    user = django_user_model.objects.create_user(name, password="pw")
    user.groups.add(Group.objects.get_or_create(name="support")[0])
    for codename in codenames:
        user.user_permissions.add(Permission.objects.get(codename=codename))
    return django_user_model.objects.get(pk=user.pk)  # fresh permission cache


def _topics(user):
    return {t["model"] for t in build_capabilities(user)["topics"]}


def test_opt_out_topics_follow_scope_only(django_user_model):
    user = _support_user(django_user_model)
    with override_settings(ASK_AI={**ON, "REQUIRE_VIEW_PERMISSION": False}):
        assert _topics(user) == SUPPORT_MODELS


def test_topics_hide_models_without_view_permission(django_user_model):
    user = _support_user(django_user_model, "view_order")
    with override_settings(ASK_AI=ON):
        assert _topics(user) == {"testapp.Order"}


def test_relations_to_hidden_models_are_not_mentioned(django_user_model):
    user = _support_user(django_user_model, "view_order")
    with override_settings(ASK_AI=ON):
        (order,) = resolve_scope_for_user(user).visible_index()
    assert "customer" not in order.visible_field_names()
    assert "customer" in order.excluded_fields


def test_granted_models_stay_visible(django_user_model):
    user = _support_user(django_user_model, "view_order", "view_customer", "view_shipment")
    with override_settings(ASK_AI=ON):
        assert _topics(user) == SUPPORT_MODELS


def test_superuser_and_trusted_calls_unaffected(django_user_model):
    admin = django_user_model.objects.create_superuser("root", password="pw")
    with override_settings(ASK_AI=ON):
        labels_admin = {i.label for i in resolve_scope_for_user(admin).visible_index()}
        labels_trusted = {i.label for i in resolve_scope_for_user(None).visible_index()}
    assert SUPPORT_MODELS <= labels_admin
    assert labels_admin == labels_trusted
