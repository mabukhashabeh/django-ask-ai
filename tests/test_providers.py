"""Provider router: fallback, retries, circuit breaker, redaction, parsing."""

import pytest
from django.test import override_settings

from django_ask_ai.engine.outputs import extract_json, parse_typed_output
from django_ask_ai.exceptions import AskOutputError, AskProviderError
from django_ask_ai.providers import router as provider_router
from django_ask_ai.providers.base import BaseProvider, ProviderResponse, register_provider


class FailingProvider(BaseProvider):
    name = "failing"
    calls = 0

    def complete(self, **kwargs):
        type(self).calls += 1
        raise AskProviderError("boom")


class OKProvider(BaseProvider):
    name = "okprov"

    def complete(self, **kwargs):
        return ProviderResponse(text="ok", model=self.model)


register_provider("failing", FailingProvider)
register_provider("okprov", OKProvider)


ASK_AI_FALLBACK = {
    "BACKENDS": {
        "default": {"PROVIDER": "failing", "MODEL": "m"},
        "backup": {"PROVIDER": "okprov", "MODEL": "m"},
    },
    "FALLBACK_CHAIN": ["backup"],
    "PROVIDER_RETRIES": 0,
}


class TestRouterFallback:
    @override_settings(ASK_AI=ASK_AI_FALLBACK)
    def test_falls_back_to_backup(self):
        response, alias = provider_router.complete_for_task("translate", system="s", user="u")
        assert response.text == "ok"
        assert alias == "backup"

    @override_settings(
        ASK_AI={
            "BACKENDS": {"default": {"PROVIDER": "failing", "MODEL": "m"}},
            "PROVIDER_RETRIES": 0,
        }
    )
    def test_all_failed_raises(self):
        with pytest.raises(AskProviderError):
            provider_router.complete_for_task("translate", system="s", user="u")

    @override_settings(
        ASK_AI={
            "BACKENDS": {"default": {"PROVIDER": "failing", "MODEL": "m"}},
            "PROVIDER_RETRIES": 2,
        }
    )
    def test_retries_counted(self):
        FailingProvider.calls = 0
        with pytest.raises(AskProviderError):
            provider_router.complete_for_task("translate", system="s", user="u")
        assert FailingProvider.calls == 3  # initial + 2 retries

    @override_settings(ASK_AI=ASK_AI_FALLBACK)
    def test_circuit_breaker_skips_failing_provider(self):
        FailingProvider.calls = 0
        for _ in range(3):
            provider_router.complete_for_task("translate", system="s", user="u")
        calls_after_three = FailingProvider.calls
        # circuit now open: failing provider must not be called again
        provider_router.complete_for_task("translate", system="s", user="u")
        assert FailingProvider.calls == calls_after_three

    @override_settings(
        ASK_AI={
            "BACKENDS": {
                "default": {"PROVIDER": "okprov", "MODEL": "m"},
                "fancy": {"PROVIDER": "okprov", "MODEL": "fancy-model"},
            },
            "ROUTING": {"format": "fancy"},
        }
    )
    def test_task_routing(self):
        response, alias = provider_router.complete_for_task("format", system="s", user="u")
        assert alias == "fancy"


class TestRedaction:
    def test_repr_hides_key(self):
        provider = OKProvider(model="m", api_key="sk-supersecret")
        assert "sk-supersecret" not in repr(provider)
        assert "[redacted]" in repr(provider)


class TestOutputParsing:
    def test_plain_json(self):
        out = parse_typed_output('{"type": "prose_answer", "value": "hi"}')
        assert out.type == "prose_answer"
        assert out.value == "hi"

    def test_fenced_json(self):
        text = 'Sure!\n```json\n{"type": "refuse", "value": "no"}\n```\nthanks'
        out = parse_typed_output(text)
        assert out.type == "refuse"

    def test_bare_json_amid_prose(self):
        text = 'Here you go: {"type": "prose_answer", "value": "42"} hope it helps'
        assert parse_typed_output(text).value == "42"

    def test_unknown_type_rejected(self):
        with pytest.raises(AskOutputError):
            parse_typed_output('{"type": "run_sql", "value": "DROP TABLE x"}')

    def test_missing_value_rejected(self):
        with pytest.raises(AskOutputError):
            parse_typed_output('{"type": "prose_answer"}')

    def test_no_json_rejected(self):
        with pytest.raises(AskOutputError):
            extract_json("I could not decide.")

    def test_non_string_value_coerced(self):
        out = parse_typed_output('{"type": "prose_answer", "value": 42}')
        assert out.value == "42"
