"""Provider ABC, response type, and registry with entry-point discovery."""

from __future__ import annotations

import abc
import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any

from ..exceptions import AskProviderError, AskTimeout


@dataclass
class ProviderResponse:
    text: str
    tokens_in: int = 0
    tokens_out: int = 0
    model: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


class BaseProvider(abc.ABC):
    """One LLM backend. Secrets are never logged; repr redacts keys."""

    name: str = "base"
    supports_json_mode: bool = False
    supports_streaming: bool = False

    def __init__(
        self,
        *,
        model: str,
        api_key: str | None = None,
        base_url: str | None = None,
        options: dict[str, Any] | None = None,
    ) -> None:
        self.model = model
        self.api_key = api_key
        self.base_url = (base_url or "").rstrip("/")
        self.options = options or {}

    def __repr__(self) -> str:
        return f"<{type(self).__name__} model={self.model!r} api_key=[redacted]>"

    @abc.abstractmethod
    def complete(
        self,
        *,
        system: str,
        user: str,
        json_schema: dict[str, Any] | None = None,
        timeout_s: float = 20.0,
        max_tokens: int = 1024,
    ) -> ProviderResponse:
        """Run one completion. Raise AskProviderError/AskTimeout on failure."""

    def count_tokens(self, text: str) -> int:
        return max(1, len(text) // 4)

    def health(self) -> bool:
        """Cheap availability probe used by ``ask_ai --doctor``."""
        try:
            self.complete(system="", user="ping", timeout_s=5.0, max_tokens=8)
            return True
        except AskProviderError:
            return False

    # -- shared HTTP helper (stdlib only, no SDK dependency) ---------------

    def _post_json(
        self,
        url: str,
        payload: dict[str, Any],
        *,
        headers: dict[str, str] | None = None,
        timeout_s: float = 20.0,
    ) -> dict[str, Any]:
        body = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json", **(headers or {})},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout_s) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8")[:500]
            except Exception:  # noqa: BLE001 - best-effort error body
                pass
            raise AskProviderError(f"{self.name} returned HTTP {exc.code}.", detail=detail) from exc
        except TimeoutError as exc:
            raise AskTimeout(f"{self.name} timed out after {timeout_s}s.") from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise AskTimeout(f"{self.name} timed out after {timeout_s}s.") from exc
            raise AskProviderError(f"{self.name} is unreachable: {exc.reason}") from exc


# -- registry -----------------------------------------------------------------

_REGISTRY: dict[str, type[BaseProvider]] = {}
_ENTRY_POINTS_LOADED = False
_BUILTINS_LOADED = False


def register_provider(name: str, cls: type[BaseProvider]) -> None:
    _REGISTRY[name] = cls


def _load_entry_points() -> None:
    """Discover third-party providers via the django_ask_ai.providers group."""
    global _ENTRY_POINTS_LOADED
    if _ENTRY_POINTS_LOADED:
        return
    _ENTRY_POINTS_LOADED = True
    try:
        from importlib.metadata import entry_points

        for entry in entry_points(group="django_ask_ai.providers"):
            try:
                _REGISTRY.setdefault(entry.name, entry.load())
            except Exception:  # noqa: BLE001 - a broken plugin must not kill startup
                continue
    except Exception:  # noqa: BLE001
        pass


def _load_builtins() -> None:
    global _BUILTINS_LOADED
    if _BUILTINS_LOADED:
        return
    _BUILTINS_LOADED = True
    from . import (  # noqa: F401
        anthropic,
        azure_openai,
        bedrock,
        cohere,
        gemini,
        groq,
        mistral,
        ollama,
        openai,
        together,
    )


def get_provider_class(name: str) -> type[BaseProvider]:
    _load_builtins()
    _load_entry_points()
    if name not in _REGISTRY:
        available = ", ".join(sorted(_REGISTRY))
        raise AskProviderError(f"Unknown provider {name!r}. Available: {available}.")
    return _REGISTRY[name]


def build_provider(config: dict[str, Any]) -> BaseProvider:
    cls = get_provider_class(config["PROVIDER"])
    return cls(
        model=config["MODEL"],
        api_key=config.get("API_KEY"),
        base_url=config.get("BASE_URL"),
        options=config.get("OPTIONS"),
    )
