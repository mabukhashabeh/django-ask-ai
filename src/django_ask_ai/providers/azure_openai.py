"""Azure OpenAI provider. BASE_URL must be the full deployment endpoint,
e.g. https://<resource>.openai.azure.com/openai/deployments/<deployment>.
"""

from __future__ import annotations

from typing import Any

from .base import BaseProvider, ProviderResponse, register_provider


class AzureOpenAIProvider(BaseProvider):
    name = "azure_openai"
    supports_json_mode = True

    def complete(
        self,
        *,
        system: str,
        user: str,
        json_schema: dict[str, Any] | None = None,
        timeout_s: float = 20.0,
        max_tokens: int = 1024,
    ) -> ProviderResponse:
        api_version = self.options.get("api_version", "2024-06-01")
        payload: dict[str, Any] = {
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        if json_schema is not None:
            payload["response_format"] = {"type": "json_object"}
        data = self._post_json(
            f"{self.base_url}/chat/completions?api-version={api_version}",
            payload,
            headers={"api-key": self.api_key or ""},
            timeout_s=timeout_s,
        )
        choice = (data.get("choices") or [{}])[0]
        usage = data.get("usage", {})
        return ProviderResponse(
            text=choice.get("message", {}).get("content", ""),
            tokens_in=int(usage.get("prompt_tokens", 0) or 0),
            tokens_out=int(usage.get("completion_tokens", 0) or 0),
            model=self.model,
            raw=data,
        )


register_provider("azure_openai", AzureOpenAIProvider)
