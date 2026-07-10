"""Every bad-config message must be actionable."""

import pytest
from django.test import override_settings

from django_ask_ai.conf import AskAISettings
from django_ask_ai.exceptions import AskConfigError


def validate_with(config):
    with override_settings(ASK_AI=config):
        settings = AskAISettings()
        settings.validate()


BASE = {"BACKENDS": {"default": {"PROVIDER": "deterministic", "MODEL": "m"}}}


def test_valid_minimal_config():
    validate_with(BASE)


def test_missing_default_backend():
    with pytest.raises(AskConfigError, match="default"):
        validate_with({"BACKENDS": {"fast": {"PROVIDER": "x", "MODEL": "m"}}})


def test_unknown_top_level_key_suggests_nearest():
    with pytest.raises(AskConfigError, match="BACKENDS"):
        validate_with({**BASE, "BACKEND": {}})


def test_backend_missing_provider():
    with pytest.raises(AskConfigError, match="PROVIDER"):
        validate_with({"BACKENDS": {"default": {"MODEL": "m"}}})


def test_backend_missing_model():
    with pytest.raises(AskConfigError, match="MODEL"):
        validate_with({"BACKENDS": {"default": {"PROVIDER": "ollama"}}})


def test_backend_unknown_key_suggests():
    with pytest.raises(AskConfigError, match="MODEL"):
        validate_with({"BACKENDS": {"default": {"PROVIDER": "ollama", "MODLE": "llama3"}}})


def test_fallback_chain_unknown_alias():
    with pytest.raises(AskConfigError, match="FALLBACK_CHAIN"):
        validate_with({**BASE, "FALLBACK_CHAIN": ["ghost"]})


def test_routing_unknown_task():
    with pytest.raises(AskConfigError, match="task"):
        validate_with({**BASE, "ROUTING": {"translte": "default"}})


def test_routing_unknown_backend():
    with pytest.raises(AskConfigError, match="unknown backend"):
        validate_with({**BASE, "ROUTING": {"translate": "ghost"}})


def test_scope_bad_data_mode():
    with pytest.raises(AskConfigError, match="aggregates_only"):
        validate_with({**BASE, "SCOPES": {"x": {"data": "some"}}})


def test_scope_unknown_key():
    with pytest.raises(AskConfigError, match="schema"):
        validate_with({**BASE, "SCOPES": {"x": {"shema": "__all__"}}})


def test_scope_bad_schema_type():
    with pytest.raises(AskConfigError, match="__all__"):
        validate_with({**BASE, "SCOPES": {"x": {"schema": 42}}})


def test_scope_bad_row_filter():
    with pytest.raises(AskConfigError, match="row_filter"):
        validate_with({**BASE, "SCOPES": {"x": {"row_filter": 42}}})


def test_negative_number_rejected():
    with pytest.raises(AskConfigError, match="MAX_ROWS"):
        validate_with({**BASE, "MAX_ROWS": -1})


def test_bool_is_not_a_number():
    with pytest.raises(AskConfigError, match="MAX_ROWS"):
        validate_with({**BASE, "MAX_ROWS": True})


def test_bad_router():
    with pytest.raises(AskConfigError, match="ROUTER"):
        validate_with({**BASE, "ROUTER": "vibes"})


def test_non_dict_ask_ai():
    with pytest.raises(AskConfigError, match="dict"):
        validate_with("nope")


def test_default_scope_preserved_when_user_adds_scopes():
    with override_settings(ASK_AI={**BASE, "SCOPES": {"support": {"schema": ["testapp"]}}}):
        settings = AskAISettings()
        assert "default" in settings.SCOPES
        assert "support" in settings.SCOPES
