"""Period breakdowns (fast path) + hard language guards."""

from __future__ import annotations

import pytest

from django_ask_ai.engine.formatter import format_answer
from django_ask_ai.engine.language import ensure_answer_language, same_script
from django_ask_ai.engine.pipeline import Pipeline
from django_ask_ai.engine.temporal import (
    is_period_breakdown_question,
    period_breakdown_expression,
    period_grain,
)
from django_ask_ai.testing import mock_llm

pytestmark = pytest.mark.django_db


def test_validation_errors_never_leak_lookup_path():
    from django_ask_ai.exceptions import AskValidationError

    err = AskValidationError(
        "Lookup path 'filter' is outside your scope.", matched_pattern="filter"
    )
    assert "lookup path" not in err.user_message.lower()
    assert "filter" not in err.user_message.lower() or "rephras" in err.user_message.lower()


def test_arabic_unknown_metric_no_internal_error(shop_data):
    with mock_llm(
        returns=[
            {
                "type": "queryset_expr",
                "value": "Order.objects.get().filter(x=1)",  # invalid
            },
            {"type": "queryset_expr", "value": "Order.objects.get()"},  # still invalid
        ]
    ):
        result = Pipeline().run("كم صافي الارباح؟")
    assert result.blocked
    assert "lookup path" not in (result.answer or "").lower()
    assert "queryset method" not in (result.answer or "").lower()
    assert "لم أفهم" in (result.answer or "") or "صافي" in (result.answer or "")


def test_spanish_refuse_rejected_for_english_question():
    from django_ask_ai.engine.language import same_script

    assert not same_script(
        "PAL",
        "La pregunta 'PAL' no es clara. ¿Podrías especificar qué métrica necesitas?",
    )


def test_german_glossary_refuse_rejected():
    from django_ask_ai.engine.language import same_script

    assert not same_script(
        "what is ppl?",
        "Im Glossar ist 'ppl' nicht erwähnt. Die bekannten Begriffe sind: revenue.",
    )


def test_unknown_what_is_zero_token_english(shop_data):
    with mock_llm(returns=["should not be called — German dump"]):
        result = Pipeline().run("what is ppl?")
    assert result.library_source == "definition"
    assert result.tokens_in == 0
    assert "not in this project" in (result.answer or "").lower()
    assert "erwähnt" not in (result.answer or "").lower()
    assert "im glossar" not in (result.answer or "").lower()
    assert "ä" not in (result.answer or "")


def test_opaque_pal_clarifies_in_english(shop_data):
    with mock_llm(returns=["should not be called"]):
        result = Pipeline().run("PAL")
    assert result.library_source == "clarify"
    assert result.tokens_in == 0
    assert "didn't understand" in (result.answer or "").lower()
    assert "¿" not in (result.answer or "")
    assert "podrías" not in (result.answer or "").lower()


def test_same_script_rejects_arabic_mixed_with_latin_codes():
    # Character-count tricks (Q3 / 2026) must not hide Arabic prose
    assert not same_script(
        "how many orders created on 2026 per quarter",
        "لم تُسجل طلبات. (Q3) في عام 2026 تم إنشاء 7 طلبات.",
    )


def test_ensure_falls_back_when_rewrite_stays_wrong():
    out = ensure_answer_language(
        "how many orders?",
        "عدد الطلبات ٧",
        rewrite=lambda q, a: "ما زال عربياً",
        fallback="4",
    )
    assert out == "4"


def test_period_grain_and_expression(shop_data):
    from tests.testapp.models import Order

    q = "how many orders created on 2026 per quarter"
    assert is_period_breakdown_question(q)
    assert period_grain(q) == "quarter"
    expr = period_breakdown_expression(Order, q)
    assert expr is not None
    assert "ExtractQuarter" in expr
    assert "placed_at__year=2026" in expr or "created_at__year=2026" in expr


def test_period_breakdown_zero_token(shop_data):
    with mock_llm(returns=["should not be called"]):
        result = Pipeline().run("how many orders created on 2026 per quarter")
    assert result.library_source == "period"
    assert result.tokens_in == 0
    assert result.answer
    assert same_script("how many orders?", result.answer)
    # shop_data orders are created "now" (2026 in this environment) — at least a digit
    assert any(ch.isdigit() for ch in result.answer)


def test_format_answer_falls_back_on_wrong_language(monkeypatch):
    from django_ask_ai.engine import formatter

    class FakeResp:
        text = "تم إنشاء ٧ طلبات في الربع الثالث."
        tokens_in = 10
        tokens_out = 20

    monkeypatch.setattr(
        formatter,
        "complete_for_task",
        lambda *a, **k: (FakeResp(), "x"),
    )
    answer, _, _ = format_answer("how many in Q3?", [{"period": 3, "n": 7}])
    assert same_script("how many in Q3?", answer)
    assert "3" in answer and "7" in answer
    assert not same_script("x", "طلبات")  # sanity: arabic still foreign
