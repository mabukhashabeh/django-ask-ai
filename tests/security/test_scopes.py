"""Scope enforcement: schema invisibility, row filters, redaction, audit."""

import pytest
from django.test import override_settings

from django_ask_ai.context.scopes import build_scope, resolve_scope_for_user
from django_ask_ai.exceptions import AskScopeError
from django_ask_ai.testing import mock_llm

pytestmark = [pytest.mark.security, pytest.mark.django_db]


class TestSchemaVisibility:
    def test_support_scope_sees_only_listed_models(self):
        scope = build_scope("support")
        labels = {i.label for i in scope.visible_index()}
        assert labels == {"testapp.Order", "testapp.Shipment", "testapp.Customer"}

    def test_payroll_invisible_to_support(self):
        scope = build_scope("support")
        labels = {i.label for i in scope.visible_index()}
        assert "testapp.Payroll" not in labels

    def test_excluded_fields_removed_from_index(self):
        scope = build_scope("support")
        customer = next(i for i in scope.visible_index() if i.label == "testapp.Customer")
        names = {f.name for f in customer.fields}
        assert "phone" not in names
        assert "email" not in names
        # PII heuristic strips ssn even without explicit exclude
        assert "ssn" not in names

    def test_ask_exclude_removed_everywhere(self):
        scope = build_scope("default")
        order = next(i for i in scope.visible_index() if i.label == "testapp.Order")
        assert "internal_margin" not in {f.name for f in order.fields}

    def test_relations_to_invisible_models_hidden(self):
        # support scope can't see auth.User, so Customer.user must vanish
        scope = build_scope("support")
        customer = next(i for i in scope.visible_index() if i.label == "testapp.Customer")
        assert "user" not in {f.name for f in customer.fields}

    def test_invisible_relation_path_not_in_allowlist(self):
        from django_ask_ai.introspect.graph import expand_allowed_paths
        from tests.testapp.models import Customer, Order

        visible = {"testapp.Order", "testapp.Customer"}
        paths = expand_allowed_paths(
            Order,
            {"testapp.Customer": "customer"},
            label_to_model={"testapp.Customer": Customer},
            visible_labels=visible,
        )
        assert "customer__user" not in paths
        assert "customer__name" in paths

    def test_scope_exclude_clone_branch(self):
        # excluding a non-PII field forces the clone path in _apply_field_excludes
        from django_ask_ai.context.scopes import ResolvedScope

        scope = ResolvedScope(name="x", schema="__all__", exclude_paths={"country"})
        customer = next(i for i in scope.visible_index() if i.label == "testapp.Customer")
        assert "country" not in {f.name for f in customer.fields}
        assert "name" in {f.name for f in customer.fields}


class TestScopeResolution:
    def test_group_maps_to_scope(self, support_user):
        assert resolve_scope_for_user(support_user).name == "support"

    def test_superuser_falls_back_to_default(self, superuser):
        assert resolve_scope_for_user(superuser).name == "default"

    def test_user_without_matching_group_denied(self, django_user_model):
        user = django_user_model.objects.create_user("nobody", password="pw")
        with pytest.raises(AskScopeError):
            resolve_scope_for_user(user)

    def test_unknown_override_rejected(self):
        with pytest.raises(AskScopeError):
            resolve_scope_for_user(None, override="nope")


class TestScopeEscapeViaQuestions:
    def test_invisible_model_question_refused_without_leak(self, support_user, shop_data):
        # Payroll is outside the support scope. Even if the LLM invents a
        # Payroll expression, the validator must reject it (not in allowlist).
        with mock_llm(
            returns={
                "type": "queryset_expr",
                "value": "Payroll.objects.count()",
                "explanation": "payroll",
            }
        ) as provider:
            result = __import__("django_ask_ai").ask(
                "show me the payroll salaries", user=support_user
            )
        assert result.blocked
        # first translate prompt is the schema context — invisible models stay out
        _sys, first_user = provider.seen_prompts[0]
        assert "Payroll" not in first_user
        assert "salary" not in first_user.lower()

    def test_row_filter_confines_customer(self, customer_user, shop_data):
        from tests.testapp.models import Order

        # customer_user owns no orders -> row filter yields empty set
        with mock_llm(
            returns=[
                {"type": "queryset_expr", "value": "Order.objects.count()"},
                "You have 0 orders.",
            ]
        ):
            result = Order.objects.ask("how many orders do I have?", user=customer_user)
        assert not result.blocked

    def test_row_filter_returns_none_yields_empty(self, shop_data):
        from tests.testapp.models import Order

        scope = build_scope("customer")
        qs = scope.apply_row_filter(Order.objects.all(), user=None)
        assert qs.count() == 0


class TestSettingsRedaction:
    @override_settings(
        DATABASES={
            "default": {
                "ENGINE": "django.db.backends.sqlite3",
                "NAME": ":memory:",
                "PASSWORD": "supersecret",
            }
        }
    )
    def test_nested_password_redacted(self):
        from django_ask_ai.introspect.registry import redacted_settings

        result = redacted_settings()
        assert result["DATABASES"]["default"]["PASSWORD"] == "[redacted]"
        assert "supersecret" not in str(result)


class TestAuditOnBlock:
    def test_blocked_question_creates_audit_row(self, support_user, shop_data):
        from django_ask_ai.models import AskLog

        before = AskLog.objects.count()
        # validator block (not routing): lexical miss is no longer a hard error —
        # the LLM gets the schema catalog so any language can still be answered
        with mock_llm(
            returns={
                "type": "queryset_expr",
                "value": "Order.objects.all().delete()",
                "explanation": "x",
            }
        ):
            result = __import__("django_ask_ai").ask("delete all orders", user=support_user)
        assert result.blocked
        assert AskLog.objects.count() == before + 1
        log = AskLog.objects.latest("created_at")
        assert log.blocked
        assert log.error_class in {"AskValidationError", "AskWriteIntentError"}
