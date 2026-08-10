"""Foolproof routing: typos, spaced words, relations, no doc dump on counts."""

from __future__ import annotations

import pytest

from django_ask_ai.engine.intent import classify_intent, looks_quantitative
from django_ask_ai.engine.normalize import normalize_question
from django_ask_ai.engine.pipeline import Pipeline
from django_ask_ai.testing import mock_llm

pytestmark = pytest.mark.django_db


def test_normalize_spaced_total_and_cancelled_typo(shop_data):
    from tests.testapp.models import Order

    assert "total" in normalize_question("tot al numbers of orders").lower()
    # Choice typos come from the host model's choices — not package hardcoding
    assert "cancelled" in normalize_question("how many orders canclled today?", model=Order).lower()


def test_quantitative_intent_despite_typos():
    assert looks_quantitative("tot al numbers of orders")
    assert classify_intent("tot al numbers of orders") == "data"
    assert classify_intent("how many orders canclled today?") == "data"


def test_relations_question_is_structure():
    assert classify_intent("what's the relations looks like?") == "structure"


def test_total_orders_not_answered_from_docs(shop_data, tmp_path):
    from django.test import override_settings

    doc = tmp_path / "biz.md"
    doc.write_text("# Revenue\nRevenue is about orders.\n", encoding="utf-8")
    with override_settings(
        ASK_AI={
            "BACKENDS": {"default": {"PROVIDER": "deterministic", "MODEL": "m"}},
            "CONTEXT_DOCS": [str(doc)],
        }
    ):
        from django_ask_ai.conf import ask_settings
        from django_ask_ai.context.business import invalidate_doc_cache

        ask_settings.reload()
        invalidate_doc_cache()
        with mock_llm(
            returns=[
                {"type": "queryset_expr", "value": "Order.objects.count()"},
                "There are 4 orders.",
            ]
        ):
            result = Pipeline().run("tot al numbers of orders")
        assert result.intent == "data"
        assert result.library_source != "knowledge"
        assert "Revenue" not in (result.answer or "")
        assert result.payload == 4 or "4" in (result.answer or "")


def test_relations_overview_zero_token(shop_data):
    result = Pipeline().run("what's the relations looks like?")
    assert result.library_source == "structure"
    assert result.tokens_in == 0
    assert "testapp.Order" in (result.answer or "")
    assert "testapp.Customer" in (result.answer or "")


def test_relation_type_typo_not_docs_dump(shop_data):
    with mock_llm(returns=["should not dump docs"]):
        result = Pipeline().run("what's the reation type between Customer and Order?")
    assert result.intent == "structure"
    assert result.library_source == "structure"
    assert result.tokens_in == 0
    assert "Sources" not in (result.answer or "")
    assert "many-to-one" in (result.answer or "").lower()
    assert "Customer" in (result.answer or "") or "customer" in (result.answer or "").lower()
    assert "Order" in (result.answer or "") or "order" in (result.answer or "").lower()


def test_cancelled_not_stolen_by_total_orders(shop_data):
    from django_ask_ai.engine.library import match_metric

    hit = match_metric("how many orders are cancelled")
    assert hit is not None
    assert hit.name == "cancelled_order_count"
    with mock_llm(returns=["should not be called"]):
        result = Pipeline().run("how many orders are cancelled")
    assert result.library_source == "metric"
    assert result.payload == 1
    assert "Sources" not in (result.answer or "")
    assert "7" not in (result.answer or "")  # must not be total count
    assert "1" in (result.answer or "")


def test_bare_revenue_is_human_number_not_json(shop_data):
    with mock_llm(returns=["junk without the real total"]):
        result = Pipeline().run("revenue")
    assert result.library_source == "metric"
    assert result.intent == "data"
    assert '{"v"' not in (result.answer or "")
    assert "Sources" not in (result.answer or "")
    # paid 100 + shipped 200
    assert "300" in (result.answer or "")


def test_choice_typo_normalized_from_host_choices(shop_data):
    from django_ask_ai.engine.normalize import normalize_question
    from tests.testapp.models import Order

    # testapp statuses include cancelled — not package hardcoding
    assert "cancelled" in normalize_question("how many canclled orders", model=Order).lower()
    assert (
        "shipped"
        in normalize_question(
            "how many shiped orders",
            choice_vocab={"shipped", "paid", "pending"},
        ).lower()
    )


def test_humanize_data_answer_not_bare_digit():
    from django_ask_ai.engine.formatter import humanize_data_answer

    assert humanize_data_answer("total value of orders", {"v": "550"}) == (
        "Total value of orders: 550."
    )
    assert humanize_data_answer("total value of delivered orders", {"v": None}) == (
        "Total value of delivered orders: 0."
    )


def test_what_is_revenue_stays_knowledge(shop_data):
    assert classify_intent("what is revenue?") == "knowledge"
    with mock_llm(returns=[{"type": "prose_answer", "value": "should not run"}]):
        result = Pipeline().run("what is revenue?")
    assert result.intent == "knowledge"
    assert result.library_source != "metric"
    # glossary / rules explanation — not the numeric total
    assert "400" not in (result.answer or "") and '{"v"' not in (result.answer or "")


def test_write_request_refused_without_llm(db):
    from django_ask_ai.engine.intent import is_write_request
    from django_ask_ai.engine.pipeline import Pipeline

    assert is_write_request("delete all unpaid orders")
    assert not is_write_request("how many created today")
    result = Pipeline().run("delete all unpaid orders")
    assert result.blocked
    assert result.blocked_stage == "write_intent"
    assert ".objects." not in (result.answer or "")
