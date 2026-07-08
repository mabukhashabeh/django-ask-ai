"""Testing utilities so downstream CI never touches a real provider."""

from __future__ import annotations

import contextlib
import functools
import json
from typing import Any, Callable, Iterator

from .providers.base import BaseProvider, ProviderResponse, register_provider


class DeterministicProvider(BaseProvider):
    """Returns canned responses in order (then repeats the last one)."""

    name = "deterministic"
    supports_json_mode = True

    responses: list[str] = ["{}"]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("model", "deterministic")
        super().__init__(**kwargs)
        self._calls = 0
        self.seen_prompts: list[tuple[str, str]] = []

    def complete(
        self,
        *,
        system: str,
        user: str,
        json_schema: dict[str, Any] | None = None,
        timeout_s: float = 20.0,
        max_tokens: int = 1024,
    ) -> ProviderResponse:
        self.seen_prompts.append((system, user))
        index = min(self._calls, len(self.responses) - 1)
        self._calls += 1
        text = self.responses[index]
        return ProviderResponse(
            text=text,
            tokens_in=self.count_tokens(system + user),
            tokens_out=self.count_tokens(text),
            model="deterministic",
        )

    def health(self) -> bool:
        return True


register_provider("deterministic", DeterministicProvider)


@contextlib.contextmanager
def mock_llm(returns: Any | list[Any]) -> Iterator[DeterministicProvider]:
    """Patch every provider lookup to a DeterministicProvider.

    ``returns`` may be a string, a dict (JSON-encoded automatically), or a
    list of either for multi-call sequences (translate then format).

    Usage::

        with mock_llm(returns={"type": "prose_answer", "value": "42"}):
            result = MyModel.objects.ask("what is the answer?")
    """
    from .providers import router as provider_router

    items = returns if isinstance(returns, list) else [returns]
    texts = [json.dumps(item) if isinstance(item, dict) else str(item) for item in items]

    provider = DeterministicProvider()
    provider.responses = texts

    original = provider_router.get_provider
    provider_router.reset_router_state()
    provider_router.get_provider = lambda alias: provider  # type: ignore[assignment]
    try:
        yield provider
    finally:
        provider_router.get_provider = original  # type: ignore[assignment]
        provider_router.reset_router_state()


def mock_llm_decorator(returns: Any | list[Any]) -> Callable:
    """Decorator form of :func:`mock_llm`."""

    def wrap(fn: Callable) -> Callable:
        @functools.wraps(fn)
        def inner(*args: Any, **kwargs: Any) -> Any:
            with mock_llm(returns):
                return fn(*args, **kwargs)

        return inner

    return wrap
