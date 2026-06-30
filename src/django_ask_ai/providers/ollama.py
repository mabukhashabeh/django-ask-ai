"""Ollama provider — the offline-first default. Plain HTTP, no SDK."""

from __future__ import annotations

from typing import Any

from .base import BaseProvider, ProviderResponse, register_provider


class OllamaProvider(BaseProvider):
    name = "ollama"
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
        base = self.base_url or "http://localhost:11434"
        payload: dict[str, Any] = {
            "model": self.model,
            "stream": False,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "options": {"num_predict": max_tokens, **self.options.get("options", {})},
        }
        if json_schema is not None:
            payload["format"] = "json"
        data = self._post_json(f"{base}/api/chat", payload, timeout_s=timeout_s)
        message = data.get("message", {}).get("content", "")
        return ProviderResponse(
            text=message,
            tokens_in=int(data.get("prompt_eval_count", 0) or 0),
            tokens_out=int(data.get("eval_count", 0) or 0),
            model=self.model,
            raw=data,
        )

    def health(self) -> bool:
        import urllib.error
        import urllib.request

        base = self.base_url or "http://localhost:11434"
        try:
            with urllib.request.urlopen(f"{base}/api/tags", timeout=3) as response:
                return response.status == 200
        except (urllib.error.URLError, TimeoutError):
            return False


register_provider("ollama", OllamaProvider)
