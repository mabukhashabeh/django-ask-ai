"""Anthropic Messages API provider (plain HTTPS)."""

from __future__ import annotations

from typing import Any

from .base import BaseProvider, ProviderResponse, register_provider


class AnthropicProvider(BaseProvider):
    name = "anthropic"
    supports_json_mode = False  # fenced-JSON extraction is used instead

    def complete(
        self,
        *,
        system: str,
        user: str,
        json_schema: dict[str, Any] | None = None,
        timeout_s: float = 20.0,
        max_tokens: int = 1024,
    ) -> ProviderResponse:
        base = self.base_url or "https://api.anthropic.com/v1"
        payload: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        data = self._post_json(
            f"{base}/messages",
            payload,
            headers={
                "x-api-key": self.api_key or "",
                "anthropic-version": "2023-06-01",
            },
            timeout_s=timeout_s,
        )
        blocks = data.get("content") or []
        text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
        usage = data.get("usage", {})
        return ProviderResponse(
            text=text,
            tokens_in=int(usage.get("input_tokens", 0) or 0),
            tokens_out=int(usage.get("output_tokens", 0) or 0),
            model=self.model,
            raw=data,
        )


register_provider("anthropic", AnthropicProvider)
