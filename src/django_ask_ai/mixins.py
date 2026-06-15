"""AskMixin / AskManager / AskQuerySet — the developer surface."""

from __future__ import annotations

from typing import Any

from django.db import models

from .engine.pipeline import AskResult, Pipeline


class AskQuerySet(models.QuerySet):
    def ask(
        self,
        question: str,
        *,
        user: Any = None,
        scope: str | None = None,
        return_qs: bool = False,
    ) -> AskResult:
        """Ask a plain-language question anchored to this model."""
        return Pipeline().run(
            question,
            user=user,
            scope=scope,
            model=self.model,
            return_qs=return_qs,
            surface="code",
        )


class AskManager(models.Manager.from_queryset(AskQuerySet)):  # type: ignore[misc]
    pass


class AskMixin(models.Model):
    """Adds ``Model.objects.ask()`` and ``instance.ask_about()``.

    Optional class attributes:
    - ``ask_exclude``: field names invisible to the LLM everywhere
    - ``ask_business``: extra business note injected into Tier1 context
    """

    objects = AskManager()

    class Meta:
        abstract = True

    def ask_about(self, question: str, *, user: Any = None, scope: str | None = None) -> AskResult:
        """Ask about this specific record (PII-stripped single-row exception)."""
        return Pipeline().run(
            question,
            user=user,
            scope=scope,
            model=type(self),
            instance=self,
            surface="code",
        )


def ask_explain_record(instance: models.Model, *, user: Any = None, question: str = "") -> str:
    """Narrate one model instance for a non-technical user."""
    from .engine.explain_record import explain_record

    return explain_record(instance, user=user, question=question)


def ask_explain(queryset: models.QuerySet) -> str:
    """Prose explanation of what a queryset does (from its compiled SQL)."""
    from .providers.router import complete_for_task

    sql = str(queryset.query)
    response, _alias = complete_for_task(
        "analysis",
        system=(
            "Explain what this Django-generated SQL query returns, in plain "
            "language for a developer. Do not execute anything."
        ),
        user=f"Model: {queryset.model._meta.label}\nSQL: {sql}\nExplanation:",
        max_tokens=400,
    )
    return response.text.strip()


def ask_fix(queryset: models.QuerySet, context: str = "") -> str:
    """Suggestions for improving a queryset (display-only, never executed)."""
    from .providers.router import complete_for_task

    sql = str(queryset.query)
    response, _alias = complete_for_task(
        "analysis",
        system=(
            "Review this Django-generated SQL for performance or correctness "
            "issues and suggest ORM-level improvements. Suggestions only; "
            "nothing you write is executed."
        ),
        user=f"Model: {queryset.model._meta.label}\nSQL: {sql}\nContext: {context}\nReview:",
        max_tokens=500,
    )
    return response.text.strip()
