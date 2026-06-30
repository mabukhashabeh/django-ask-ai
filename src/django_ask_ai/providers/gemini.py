"""Google Gemini provider (generateContent REST API, plain HTTPS)."""

from __future__ import annotations

from typing import Any

from .base import BaseProvider, ProviderResponse, register_provider


class GeminiProvider(BaseProvider):
    name = "gemini"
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
        base = self.base_url or "https://generativelanguage.googleapis.com/v1beta"
        generation_config: dict[str, Any] = {"maxOutputTokens": max_tokens}
        if json_schema is not None:
            generation_config["responseMimeType"] = "application/json"
        payload: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": generation_config,
        }
        data = self._post_json(
            f"{base}/models/{self.model}:generateContent",
            payload,
            headers={"x-goog-api-key": self.api_key or ""},
            timeout_s=timeout_s,
        )
        candidates = data.get("candidates") or [{}]
        parts = candidates[0].get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts)
        usage = data.get("usageMetadata", {})
        return ProviderResponse(
            text=text,
            tokens_in=int(usage.get("promptTokenCount", 0) or 0),
            tokens_out=int(usage.get("candidatesTokenCount", 0) or 0),
            model=self.model,
            raw=data,
        )


register_provider("gemini", GeminiProvider)
