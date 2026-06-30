"""OpenAI-compatible chat completions provider (plain HTTPS)."""

from __future__ import annotations

from typing import Any

from .base import BaseProvider, ProviderResponse, register_provider


class OpenAIProvider(BaseProvider):
    name = "openai"
    supports_json_mode = True
    default_base_url = "https://api.openai.com/v1"

    def complete(
        self,
        *,
        system: str,
        user: str,
        json_schema: dict[str, Any] | None = None,
        timeout_s: float = 20.0,
        max_tokens: int = 1024,
    ) -> ProviderResponse:
        base = self.base_url or self.default_base_url
        payload: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        if json_schema is not None:
            payload["response_format"] = {"type": "json_object"}
        # backend OPTIONS pass straight through to the API body — lets hosts
        # set gateway/model params (e.g. OpenRouter's reasoning controls,
        # temperature) without package changes
        for key, value in self.options.items():
            payload.setdefault(key, value)
        data = self._post_json(
            f"{base}/chat/completions",
            payload,
            headers={"Authorization": f"Bearer {self.api_key}"},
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


register_provider("openai", OpenAIProvider)
