"""Exception tree for django-ask-ai.

Every surface converts these into human-readable answers; tracebacks never
reach end users. Full detail is stored in the audit log.
"""

from __future__ import annotations


class AskError(Exception):
    """Base class for all django-ask-ai errors."""

    default_message = "Something went wrong while answering your question."

    def __init__(self, message: str | None = None, **details: object) -> None:
        self.details = details
        super().__init__(message or self.default_message)

    @property
    def user_message(self) -> str:
        """Message safe to show to non-developer users."""
        return str(self)


class AskConfigError(AskError):
    """Raised at startup when the ASK_AI setting is invalid."""

    default_message = "django-ask-ai is misconfigured."


class AskScopeError(AskError):
    """Raised when a user has no resolvable scope or the scope is invalid."""

    default_message = "You do not have a scope that allows asking questions."


class AskPermissionError(AskScopeError):
    """Raised when REQUIRE_VIEW_PERMISSION is on and a view permission is missing."""

    default_message = "You do not have permission to view the data this question needs."

    def __init__(
        self,
        message: str | None = None,
        *,
        missing_models: list[str] | None = None,
        **details: object,
    ) -> None:
        self.missing_models = missing_models or []
        super().__init__(message, **details)


class AskRoutingError(AskError):
    """Raised when no visible model matches the question."""

    default_message = "I could not match your question to anything I can see."

    def __init__(
        self,
        message: str | None = None,
        *,
        visible_models: list[str] | None = None,
        **details: object,
    ) -> None:
        self.visible_models = visible_models or []
        super().__init__(message, **details)

    @property
    def user_message(self) -> str:
        base = str(self)
        if self.visible_models:
            listing = ", ".join(sorted(self.visible_models)[:20])
            return f"{base} Here is what I can see: {listing}."
        return base


class AskValidationError(AskError):
    """Raised when a generated expression fails AST validation."""

    default_message = "The generated query was blocked by the safety validator."

    # Substrings that mean the exception text is an internal validator detail.
    _INTERNAL_MARKERS = (
        "lookup path",
        "queryset method",
        "blocked pattern",
        "filter(",
        "timezone.",
        "expression",
        "not allowed",
        "outside your scope",
        "ast.",
        "attribute '",
        'attribute "',
    )

    @property
    def user_message(self) -> str:
        # Never leak validator / ORM internals to end users.
        if self.matched_pattern == "temporal-intent":
            return (
                "I understood you mean today or yesterday, but could not build a "
                "safe date filter for that question. Try naming the model "
                "or ask without a day."
            )
        msg = str(self)
        low = msg.lower()
        if any(m in low for m in self._INTERNAL_MARKERS):
            return (
                "I could not safely answer that from your data. "
                "Try rephrasing, or ask about something defined in this project "
                "(counts, statuses, or a governed metric)."
            )
        return msg

    def __init__(
        self,
        message: str | None = None,
        *,
        matched_pattern: str | None = None,
        **details: object,
    ) -> None:
        self.matched_pattern = matched_pattern
        super().__init__(message, **details)


class AskWriteIntentError(AskValidationError):
    """Recorded when a question asks to change data and is refused before the LLM."""

    default_message = (
        "I can only answer read-only questions. "
        "Deletes, updates, and other writes are not allowed."
    )

    @property
    def user_message(self) -> str:
        # plain refusal; nothing internal to hide (the base class would)
        return str(self)


class AskCostError(AskError):
    """Raised when a query exceeds the configured cost gate."""

    default_message = "This question would scan too much data to run safely."

    def __init__(
        self,
        message: str | None = None,
        *,
        estimated_cost: float | None = None,
        limit: float | None = None,
        **details: object,
    ) -> None:
        self.estimated_cost = estimated_cost
        self.limit = limit
        super().__init__(message, **details)

    @property
    def user_message(self) -> str:
        msg = str(self)
        if self.estimated_cost is not None and self.limit is not None:
            msg += (
                f" (estimated cost {self.estimated_cost:,.0f} > limit {self.limit:,.0f};"
                ' raise ASK_AI["MAX_QUERY_COST"] to allow it)'
            )
        return msg


class AskConfirmError(AskError):
    """Raised when cost is above CONFIRM_ABOVE_COST but below the hard gate."""

    default_message = "This question looks expensive. Re-ask with confirm=True to run it."

    def __init__(
        self,
        message: str | None = None,
        *,
        estimated_cost: float | None = None,
        limit: float | None = None,
        **details: object,
    ) -> None:
        self.estimated_cost = estimated_cost
        self.limit = limit
        super().__init__(message, **details)

    @property
    def user_message(self) -> str:
        msg = str(self)
        if self.estimated_cost is not None and self.limit is not None:
            msg += (
                f" (estimated cost {self.estimated_cost:,.0f} > confirm threshold "
                f"{self.limit:,.0f})"
            )
        return msg


class AskProviderError(AskError):
    """Raised when every provider in the fallback chain failed."""

    default_message = "The AI backend is unavailable right now. Please try again."


class AskTimeout(AskProviderError):
    """Raised when a provider call times out."""

    default_message = "The AI backend took too long to respond."


class AskOutputError(AskError):
    """Raised when the LLM output cannot be parsed into a typed output."""

    default_message = (
        "I could not turn that into a safe answer. Please rephrase the question and try again."
    )

    @property
    def user_message(self) -> str:
        # Keep parse diagnostics in the exception/log; never show them in chat.
        return self.default_message


class AskAuditError(AskError):
    """Raised when AUDIT_REQUIRED is on and the audit log cannot be written."""

    default_message = (
        "I can't answer right now because this question could not be recorded "
        "in the audit log. Please try again later."
    )


class AskQueryTimeoutError(AskError):
    """Raised when the database stops a query at ASK_AI["STATEMENT_TIMEOUT_MS"]."""

    default_message = "This question took too long to answer, so the query was stopped."

    def __init__(
        self,
        message: str | None = None,
        *,
        timeout_ms: int | None = None,
        **details: object,
    ) -> None:
        self.timeout_ms = timeout_ms
        super().__init__(message, **details)

    @property
    def user_message(self) -> str:
        msg = str(self)
        if self.timeout_ms:
            msg += f" (limit {self.timeout_ms / 1000:g} seconds)"
        return msg + " Try a narrower question, for example a shorter date range."
