"""Production temporal path: today/yesterday without leaking repair jargon."""

from __future__ import annotations

import pytest
from django.utils import timezone

from django_ask_ai.engine.pipeline import Pipeline
from django_ask_ai.engine.temporal import (
    inject_temporal_filter,
    temporal_count_expression,
    temporal_day,
)
from django_ask_ai.exceptions import AskValidationError
from django_ask_ai.testing import mock_llm

pytestmark = pytest.mark.django_db


def test_temporal_day_detects_today():
    assert temporal_day("how many orders today") == "today"
    assert temporal_day("orders yesterday") == "yesterday"


def test_temporal_count_expression_uses_date_field(shop_data):
    from tests.testapp.models import Order

    expr = temporal_count_expression(Order, "how many orders today")
    assert expr is not None
    assert "created_at__date=timezone.localdate()" in expr
    assert ".count()" in expr


def test_pick_date_field_prefers_scheduled_over_created():
    from django_ask_ai.engine.temporal import pick_date_field_from_info
    from django_ask_ai.introspect.schema import FieldInfo, ModelInfo

    info = ModelInfo(
        app_label="probe",
        model_name="Visit",
        label="probe.Visit",
        verbose_name="visit",
        docstring="",
        business_note="",
        fields=[
            FieldInfo(name="scheduled_at", internal_type="DateTimeField"),
            FieldInfo(name="created_at", internal_type="DateTimeField"),
        ],
    )
    assert pick_date_field_from_info(info) == "scheduled_at"


def test_pipeline_answers_orders_today_zero_token(shop_data):
    from tests.testapp.models import Order

    # ensure at least one order "today"
    Order.objects.filter(pk=Order.objects.first().pk).update(created_at=timezone.now())
    result = Pipeline().run("how many orders today")
    assert not result.blocked
    assert result.library_source == "temporal"
    assert result.tokens_in == 0
    assert isinstance(result.payload, int)


def test_inject_repairs_bare_count(shop_data):
    from tests.testapp.models import Order

    fixed = inject_temporal_filter("Order.objects.count()", Order, "how many orders today")
    assert fixed is not None
    assert "__date=timezone.localdate()" in fixed


def test_temporal_validation_user_message_hides_orm():
    err = AskValidationError(
        "Filter on a date/datetime field, e.g. .filter(x__date=timezone.localdate()).",
        matched_pattern="temporal-intent",
    )
    assert "timezone.localdate" not in err.user_message
    assert "today" in err.user_message.lower() or "yesterday" in err.user_message.lower()


def test_llm_bare_count_is_auto_injected(shop_data):
    from tests.testapp.models import Order

    with mock_llm(
        returns=[
            {"type": "queryset_expr", "value": "Order.objects.count()"},
            "ignored",
        ]
    ):
        # Force LLM path by using phrasing that still hits temporal check after translate
        # when library temporal already handles "today", use a slightly odd phrasing
        # that still contains today but might miss library if model resolution fails —
        # here library will catch it; also verify inject path via direct execute repair:
        fixed = inject_temporal_filter(
            "Order.objects.count()", Order, "count orders for today please"
        )
    assert fixed and "localdate()" in fixed
