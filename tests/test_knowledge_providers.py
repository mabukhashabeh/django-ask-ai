"""Intent routing + ContextProvider KB cross-check."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from django_ask_ai.context.providers.base import ContextSnippet, merge_answer_with_kb
from django_ask_ai.context.providers.mcp import McpContextProvider
from django_ask_ai.context.providers.registry import reset_providers, search_knowledge
from django_ask_ai.engine.intent import classify_intent, needs_knowledge_base
from django_ask_ai.engine.pipeline import ask


class _FakeKb:
    name = "fake"

    def supports(self, intent: str) -> bool:
        return intent in {"knowledge", "decision"}

    def search(self, question, *, scope, intent, limit=5):
        return [
            ContextSnippet(
                title="Refund policy",
                excerpt="Refunds allowed within 14 days of delivery.",
                source="fake",
                url="https://kb.example/refund",
                score=10.0,
            )
        ]


def test_classify_intent_data_vs_knowledge_vs_decision():
    assert classify_intent("How many orders were paid?") == "data"
    assert classify_intent("What is the refund policy?") == "knowledge"
    assert classify_intent("What is a company?") == "knowledge"
    assert classify_intent("Should we prioritize refunds this week?") == "decision"
    assert needs_knowledge_base("data") is False
    assert needs_knowledge_base("knowledge") is True
    assert needs_knowledge_base("decision") is True


def test_search_knowledge_skipped_for_data_intent():
    with patch(
        "django_ask_ai.context.providers.registry.get_providers",
        return_value=[_FakeKb()],
    ):
        assert search_knowledge("how many?", scope="default", intent="data") == []
        hits = search_knowledge("refund policy", scope="default", intent="knowledge")
        assert len(hits) == 1
        assert hits[0].title == "Refund policy"


def test_mcp_blocks_write_tools():
    p = McpContextProvider(
        url="http://example/mcp",
        tool="jira_create_issue",
        allowed_tools=["jira_create_issue"],
    )
    assert p.search("x", scope="default", intent="knowledge") == []


def test_merge_answer_appends_sources():
    out = merge_answer_with_kb(
        "Refunds are limited.",
        [
            ContextSnippet(
                title="POL-1",
                excerpt="14 days",
                source="jira",
                url="https://jira/POL-1",
            )
        ],
    )
    assert "Refunds are limited." in out
    assert "Sources:" in out
    assert "https://jira/POL-1" in out


@pytest.mark.django_db
def test_pipeline_knowledge_uses_kb_not_orm(settings):
    reset_providers()
    with patch(
        "django_ask_ai.context.providers.registry.get_providers",
        return_value=[_FakeKb()],
    ):
        result = ask("What is our refund policy documentation?")
    assert result.intent == "knowledge"
    assert result.citations
    assert "14 days" in (result.answer or "")
    assert result.citations[0]["source"] == "fake"
    assert "Sources:" in (result.answer or "")


@pytest.mark.django_db
def test_pipeline_data_does_not_call_kb(shop_data):
    called = {"n": 0}

    class Counting(_FakeKb):
        def search(self, *a, **k):
            called["n"] += 1
            return super().search(*a, **k)

    with patch(
        "django_ask_ai.context.providers.registry.get_providers",
        return_value=[Counting()],
    ):
        from django_ask_ai.engine.pipeline import Pipeline

        # force library metric path avoided; just ensure intent is data and KB stage skipped
        result = Pipeline().run("How many customers are there?")
    assert result.intent == "data"
    assert called["n"] == 0
    assert result.citations == []
