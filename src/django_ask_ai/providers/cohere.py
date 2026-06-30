"""Cohere Chat API provider (plain HTTPS)."""

from __future__ import annotations

from typing import Any

from .base import BaseProvider, ProviderResponse, register_provider


class CohereProvider(BaseProvider):
    name = "cohere"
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
        base = self.base_url or "https://api.cohere.com/v2"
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
        data = self._post_json(
            f"{base}/chat",
            payload,
            headers={"Authorization": f"Bearer {self.api_key}"},
            timeout_s=timeout_s,
        )
        content = data.get("message", {}).get("content") or []
        text = "".join(b.get("text", "") for b in content if b.get("type") == "text")
        usage = data.get("usage", {}).get("tokens", {})
        return ProviderResponse(
            text=text,
            tokens_in=int(usage.get("input_tokens", 0) or 0),
            tokens_out=int(usage.get("output_tokens", 0) or 0),
            model=self.model,
            raw=data,
        )


register_provider("cohere", CohereProvider)
