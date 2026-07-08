"""The executor must apply row filters BEFORE terminal query execution."""

import pytest
from django.db.models import Q

from django_ask_ai.context.scopes import ResolvedScope
from django_ask_ai.engine.executor import normalize_expression, run_queryset_expression
from django_ask_ai.engine.validator import QuerysetValidator
from django_ask_ai.exceptions import AskValidationError

pytestmark = [pytest.mark.security, pytest.mark.django_db]

PATHS = {"status", "total", "created_at", "customer", "customer__country"}


@pytest.fixture
def validator():
    from tests.testapp.models import Customer, Order

    return QuerysetValidator({"Order": Order, "Customer": Customer}, PATHS)


def _scope(**kw):
    return ResolvedScope(name="t", schema="__all__", **kw)


class TestNormalizeRepairs:
    """LLM slips that must be repaired deterministically, never executed raw."""

    def _norm(self, expr):
        from tests.testapp.models import Order

        return normalize_expression(expr, {"Order": Order})

    def test_json_escape_artifact_repaired(self):
        # over-escaped JSON leaves a stray backslash before the closing quote
        got = self._norm('Order.objects.filter(name__icontains="test\\" ).count()')
        assert got == 'Order.objects.filter(name__icontains="test" ).count()'

    def test_smart_quotes_repaired(self):
        got = self._norm("Order.objects.filter(status=\u201cpaid\u201d).count()")
        assert got == 'Order.objects.filter(status="paid").count()'

    def test_bidi_marks_stripped(self):
        got = self._norm('Order.objects.filter(status=\u200f"paid"\u200e).count()')
        assert '"paid"' in got and "\u200f" not in got

    def test_legit_backslash_in_parseable_string_survives(self):
        expr = 'Order.objects.filter(status="a\\\\b").count()'
        assert self._norm(expr) == expr

    def test_unrepairable_stays_broken_for_validator(self):
        got = self._norm('Order.objects.filter(status="unclosed).count()')
        assert '"unclosed' in got  # validator raises the syntax error


class TestRowFilterBeforeTerminal:
    def test_count_respects_row_filter(self, validator, shop_data):
        # only paid orders visible; total orders = 4, paid = 1
        scope = _scope(row_filter=lambda user: Q(status="paid"))
        result, _qs, _expr = run_queryset_expression(
            "Order.objects.count()",
            validator,
            user=None,
            scope=scope,
            excluded_fields=set(),
        )
        assert result.payload == 1  # NOT 4 — filter applied before count()

    def test_aggregate_respects_row_filter(self, validator, shop_data):
        scope = _scope(row_filter=lambda user: Q(status="paid"))
        result, _qs, _expr = run_queryset_expression(
            'Order.objects.aggregate(t=Sum("total"))',
            validator,
            user=None,
            scope=scope,
            excluded_fields=set(),
        )
        assert result.payload["t"] in ("100.00", "100")  # only the paid order's total

    def test_first_respects_row_filter(self, validator, shop_data):
        scope = _scope(row_filter=lambda user: Q(status="cancelled"))
        result, _qs, _expr = run_queryset_expression(
            'Order.objects.order_by("total").first()',
            validator,
            user=None,
            scope=scope,
            excluded_fields=set(),
        )
        assert result.row_count == 1

    def test_slice_respects_row_filter(self, validator, shop_data):
        scope = _scope(row_filter=lambda user: Q(status="paid"))
        result, _qs, _expr = run_queryset_expression(
            "Order.objects.all()[:10]",
            validator,
            user=None,
            scope=scope,
            excluded_fields=set(),
        )
        assert result.row_count == 1


class TestAggregatesOnlyShape:
    def test_return_qs_lazy(self, validator, shop_data):
        result, qs, _expr = run_queryset_expression(
            'Order.objects.filter(status="paid")',
            validator,
            user=None,
            scope=_scope(),
            excluded_fields=set(),
            return_qs=True,
        )
        assert result is None
        assert qs.count() == 1

    def test_non_queryset_core_rejected(self, validator, shop_data):
        # a bare aggregate on a value is not a queryset core
        with pytest.raises(AskValidationError):
            run_queryset_expression(
                "Count('id')",
                validator,
                user=None,
                scope=_scope(),
                excluded_fields=set(),
            )
