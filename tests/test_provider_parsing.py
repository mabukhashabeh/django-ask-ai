"""Each provider parses its API shape correctly (HTTP mocked)."""

import pytest

from django_ask_ai.exceptions import AskProviderError, AskTimeout
from django_ask_ai.providers.anthropic import AnthropicProvider
from django_ask_ai.providers.azure_openai import AzureOpenAIProvider
from django_ask_ai.providers.cohere import CohereProvider
from django_ask_ai.providers.gemini import GeminiProvider
from django_ask_ai.providers.groq import GroqProvider
from django_ask_ai.providers.mistral import MistralProvider
from django_ask_ai.providers.ollama import OllamaProvider
from django_ask_ai.providers.openai import OpenAIProvider
from django_ask_ai.providers.together import TogetherProvider


def patch_post(monkeypatch, provider, payload, capture=None):
    def fake(url, body, *, headers=None, timeout_s=20.0):
        if capture is not None:
            capture.update({"url": url, "body": body, "headers": headers or {}})
        return payload

    monkeypatch.setattr(provider, "_post_json", fake)


class TestOllama:
    def test_parses_chat_response(self, monkeypatch):
        provider = OllamaProvider(model="llama3")
        capture = {}
        patch_post(
            monkeypatch,
            provider,
            {"message": {"content": "hi"}, "prompt_eval_count": 10, "eval_count": 5},
            capture,
        )
        response = provider.complete(system="s", user="u", json_schema={})
        assert response.text == "hi"
        assert response.tokens_in == 10
        assert response.tokens_out == 5
        assert capture["url"].endswith("/api/chat")
        assert capture["body"]["format"] == "json"

    def test_default_base_url(self, monkeypatch):
        provider = OllamaProvider(model="llama3")
        capture = {}
        patch_post(monkeypatch, provider, {"message": {"content": ""}}, capture)
        provider.complete(system="", user="u")
        assert capture["url"].startswith("http://localhost:11434")


class TestOpenAICompatible:
    @pytest.mark.parametrize(
        "cls,expected_host",
        [
            (OpenAIProvider, "api.openai.com"),
            (GroqProvider, "api.groq.com"),
            (MistralProvider, "api.mistral.ai"),
            (TogetherProvider, "api.together.xyz"),
        ],
    )
    def test_parses_and_routes(self, monkeypatch, cls, expected_host):
        provider = cls(model="m", api_key="sk-x")
        capture = {}
        patch_post(
            monkeypatch,
            provider,
            {
                "choices": [{"message": {"content": "answer"}}],
                "usage": {"prompt_tokens": 7, "completion_tokens": 3},
            },
            capture,
        )
        response = provider.complete(system="s", user="u", json_schema={})
        assert response.text == "answer"
        assert response.tokens_in == 7
        assert expected_host in capture["url"]
        assert capture["headers"]["Authorization"] == "Bearer sk-x"
        assert capture["body"]["response_format"] == {"type": "json_object"}


class TestAnthropic:
    def test_parses_content_blocks(self, monkeypatch):
        provider = AnthropicProvider(model="claude", api_key="k")
        capture = {}
        patch_post(
            monkeypatch,
            provider,
            {
                "content": [{"type": "text", "text": "hello"}],
                "usage": {"input_tokens": 4, "output_tokens": 2},
            },
            capture,
        )
        response = provider.complete(system="s", user="u")
        assert response.text == "hello"
        assert capture["headers"]["x-api-key"] == "k"


class TestGemini:
    def test_parses_candidates(self, monkeypatch):
        provider = GeminiProvider(model="gemini-2.0-flash", api_key="k")
        capture = {}
        patch_post(
            monkeypatch,
            provider,
            {
                "candidates": [{"content": {"parts": [{"text": "hey"}]}}],
                "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 1},
            },
            capture,
        )
        response = provider.complete(system="s", user="u", json_schema={})
        assert response.text == "hey"
        assert "generateContent" in capture["url"]
        assert capture["body"]["generationConfig"]["responseMimeType"] == "application/json"


class TestCohere:
    def test_parses_v2_chat(self, monkeypatch):
        provider = CohereProvider(model="command", api_key="k")
        patch_post(
            monkeypatch,
            provider,
            {
                "message": {"content": [{"type": "text", "text": "yo"}]},
                "usage": {"tokens": {"input_tokens": 2, "output_tokens": 1}},
            },
        )
        response = provider.complete(system="s", user="u")
        assert response.text == "yo"


class TestAzure:
    def test_uses_api_key_header_and_version(self, monkeypatch):
        provider = AzureOpenAIProvider(
            model="gpt", api_key="k", base_url="https://r.openai.azure.com/openai/deployments/d"
        )
        capture = {}
        patch_post(
            monkeypatch,
            provider,
            {"choices": [{"message": {"content": "ok"}}], "usage": {}},
            capture,
        )
        provider.complete(system="s", user="u")
        assert "api-version=" in capture["url"]
        assert capture["headers"]["api-key"] == "k"


class TestHTTPErrors:
    def _provider(self):
        return OllamaProvider(model="llama3", base_url="http://localhost:1")

    def test_http_error_wrapped(self, monkeypatch):
        import io
        import urllib.error
        import urllib.request

        def raise_http(*args, **kwargs):
            raise urllib.error.HTTPError("http://x", 500, "boom", {}, io.BytesIO(b"detail"))

        monkeypatch.setattr(urllib.request, "urlopen", raise_http)
        with pytest.raises(AskProviderError, match="HTTP 500"):
            self._provider().complete(system="s", user="u")

    def test_timeout_wrapped(self, monkeypatch):
        import urllib.request

        def raise_timeout(*args, **kwargs):
            raise TimeoutError()

        monkeypatch.setattr(urllib.request, "urlopen", raise_timeout)
        with pytest.raises(AskTimeout):
            self._provider().complete(system="s", user="u")

    def test_unreachable_wrapped(self, monkeypatch):
        import urllib.error
        import urllib.request

        def raise_url(*args, **kwargs):
            raise urllib.error.URLError("refused")

        monkeypatch.setattr(urllib.request, "urlopen", raise_url)
        with pytest.raises(AskProviderError, match="unreachable"):
            self._provider().complete(system="s", user="u")

    def test_ollama_health_false_when_down(self):
        assert OllamaProvider(model="m", base_url="http://localhost:1").health() is False


class TestRegistry:
    def test_unknown_provider_lists_available(self):
        from django_ask_ai.providers.base import get_provider_class

        with pytest.raises(AskProviderError, match="Available"):
            get_provider_class("nonexistent")

    def test_all_builtins_registered(self):
        from django_ask_ai.providers.base import get_provider_class

        for name in [
            "ollama",
            "openai",
            "anthropic",
            "groq",
            "gemini",
            "mistral",
            "cohere",
            "azure_openai",
            "bedrock",
            "together",
        ]:
            assert get_provider_class(name)

    def test_count_tokens_heuristic(self):
        provider = OllamaProvider(model="m")
        assert provider.count_tokens("abcd" * 10) == 10


class TestBedrock:
    def test_missing_boto3_raises_helpful_error(self, monkeypatch):
        import builtins

        from django_ask_ai.providers.bedrock import BedrockProvider

        real_import = builtins.__import__

        def no_boto(name, *args, **kwargs):
            if name.startswith("boto3") or name.startswith("botocore"):
                raise ImportError(name)
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", no_boto)
        with pytest.raises(AskProviderError, match="bedrock"):
            BedrockProvider(model="m").complete(system="s", user="u")
