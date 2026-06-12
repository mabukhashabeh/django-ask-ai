"""django-ask-ai — your project can answer questions now.

Public API is re-exported here only. Heavy imports are deferred so the
package can be imported before Django settings are configured.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

__version__ = "0.1.0"

__all__ = [
    "AskMixin",
    "AskManager",
    "AskQuerySet",
    "AskAdminMixin",
    "ask",
    "ask_explain",
    "ask_explain_record",
    "ask_improve",
    "mock_llm",
    "DeterministicProvider",
    "__version__",
]

if TYPE_CHECKING:
    from .engine.pipeline import ask
    from .mixins import (
        AskManager,
        AskMixin,
        AskQuerySet,
        ask_explain,
        ask_explain_record,
        ask_improve,
    )
    from .surfaces.admin import AskAdminMixin
    from .testing import DeterministicProvider, mock_llm


def __getattr__(name: str) -> Any:
    if name in {
        "AskMixin",
        "AskManager",
        "AskQuerySet",
        "ask_explain",
        "ask_explain_record",
        "ask_improve",
    }:
        from . import mixins

        return getattr(mixins, name)
    if name == "AskAdminMixin":
        from .surfaces.admin import AskAdminMixin

        return AskAdminMixin
    if name == "ask":
        from .engine.pipeline import ask

        return ask
    if name in {"mock_llm", "DeterministicProvider"}:
        from . import testing

        return getattr(testing, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
