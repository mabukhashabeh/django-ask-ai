"""Tests for cache-backed ephemeral state."""

from __future__ import annotations

import pytest

from django_ask_ai.cache_store import delete, get_json, set_json
from django_ask_ai.session import ConversationSession

pytestmark = pytest.mark.django_db


class TestCacheStore:
    def test_roundtrip(self):
        set_json("aggregate", "abc", {"payload": 4}, timeout=60)
        assert get_json("aggregate", "abc") == {"payload": 4}
        delete("aggregate", "abc")
        assert get_json("aggregate", "abc") is None

    def test_pipeline_populates_aggregate_cache(self, shop_data):
        from django.test import override_settings

        from django_ask_ai.engine import guardrails
        from django_ask_ai.introspect.schema import compute_schema_hash
        from django_ask_ai.testing import mock_llm
        from tests.testapp.models import Order

        with override_settings(
            ASK_AI={
                "BACKENDS": {"default": {"PROVIDER": "deterministic", "MODEL": "m"}},
                "CACHE_AGGREGATES_S": 300,
            }
        ):
            from django_ask_ai.conf import ask_settings

            ask_settings.reload()
            key = guardrails.cache_key("default", "how many orders?", compute_schema_hash())
            with mock_llm(
                returns=[
                    {"type": "queryset_expr", "value": "Order.objects.count()"},
                    "4 orders.",
                ]
            ):
                Order.objects.ask("how many orders?")
            hit = guardrails.cache_get(key)
            assert hit is not None, "pipeline should write aggregate cache"
            assert "4" in hit["answer"]


class TestConversationSession:
    def test_create_load_append(self, django_user_model):
        user = django_user_model.objects.create_user("u", password="pw")
        session = ConversationSession.create(user=user, scope_name="default")
        assert session.session_id

        loaded = ConversationSession.load(session.session_id, user_id=user.pk)
        assert loaded is not None
        assert loaded.scope == "default"

        loaded.append_turn("how many?", "four")
        again = ConversationSession.load(session.session_id, user_id=user.pk)
        assert again is not None
        assert len(again.history) == 1

    def test_wrong_user_denied(self, django_user_model):
        u1 = django_user_model.objects.create_user("u1", password="pw")
        u2 = django_user_model.objects.create_user("u2", password="pw")
        session = ConversationSession.create(user=u1, scope_name="default")
        assert ConversationSession.load(session.session_id, user_id=u2.pk) is None
