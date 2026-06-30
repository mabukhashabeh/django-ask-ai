"""Per-task provider routing with fallback chain, retries, circuit breaker."""

from __future__ import annotations

import random
import time
from typing import Any

from ..conf import ask_settings
from ..exceptions import AskProviderError, AskTimeout
from .base import BaseProvider, ProviderResponse, build_provider

_PROVIDER_CACHE: dict[str, BaseProvider] = {}

# alias -> (consecutive_failures, skip_until_timestamp)
_CIRCUIT: dict[str, tuple[int, float]] = {}
_CIRCUIT_THRESHOLD = 3
_CIRCUIT_COOLDOWN_S = 60.0


def reset_router_state() -> None:
    """Test hook: clear provider cache and circuit breaker state."""
    _PROVIDER_CACHE.clear()
    _CIRCUIT.clear()


def get_provider(alias: str) -> BaseProvider:
    if alias not in _PROVIDER_CACHE:
        backends = ask_settings.BACKENDS
        if alias not in backends:
            raise AskProviderError(f"Unknown backend alias {alias!r}.")
        _PROVIDER_CACHE[alias] = build_provider(backends[alias])
    return _PROVIDER_CACHE[alias]


def _alias_for_task(task: str) -> str:
    return ask_settings.ROUTING.get(task, "default")


def _circuit_open(alias: str) -> bool:
    failures, skip_until = _CIRCUIT.get(alias, (0, 0.0))
    return failures >= _CIRCUIT_THRESHOLD and time.monotonic() < skip_until


def _record_failure(alias: str) -> None:
    failures, _ = _CIRCUIT.get(alias, (0, 0.0))
    failures += 1
    skip_until = time.monotonic() + _CIRCUIT_COOLDOWN_S if failures >= _CIRCUIT_THRESHOLD else 0.0
    _CIRCUIT[alias] = (failures, skip_until)


def _record_success(alias: str) -> None:
    _CIRCUIT.pop(alias, None)


def complete_for_task(
    task: str,
    *,
    system: str,
    user: str,
    json_schema: dict[str, Any] | None = None,
    max_tokens: int = 1024,
) -> tuple[ProviderResponse, str]:
    """Run a completion for a logical task, honoring routing + fallbacks.

    Returns (response, alias_used). Raises AskProviderError when the primary
    and every fallback alias failed.
    """
    primary = _alias_for_task(task)
    chain = [primary] + [a for a in ask_settings.FALLBACK_CHAIN if a != primary]
    timeout_s = float(ask_settings.PROVIDER_TIMEOUT_S)
    retries = int(ask_settings.PROVIDER_RETRIES)

    last_error: AskProviderError | None = None
    for alias in chain:
        if _circuit_open(alias):
            continue
        provider = get_provider(alias)
        for attempt in range(retries + 1):
            try:
                response = provider.complete(
                    system=system,
                    user=user,
                    json_schema=json_schema if provider.supports_json_mode else None,
                    timeout_s=timeout_s,
                    max_tokens=max_tokens,
                )
                _record_success(alias)
                return response, alias
            except (AskProviderError, AskTimeout) as exc:
                last_error = exc
                _record_failure(alias)
                if attempt < retries:
                    backoff = (2**attempt) * 0.5 + random.uniform(0, 0.25)
                    time.sleep(backoff)
    raise last_error or AskProviderError("No provider available.")
