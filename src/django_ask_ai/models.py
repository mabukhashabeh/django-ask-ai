"""Persistent audit and certified-question models.

Ephemeral state (aggregate cache, route picks, API sessions) lives in
``ASK_AI["CACHE_ALIAS"]`` via :mod:`django_ask_ai.cache_store` — not in
package-owned tables.
"""

from __future__ import annotations

import hashlib
from typing import Any

from django.conf import settings
from django.db import models


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class AskLog(models.Model):
    """One row per question asked, including blocks and failures."""

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="ask_logs",
    )
    scope = models.CharField(max_length=100, db_index=True)
    surface = models.CharField(max_length=32, default="code")  # code|repl|admin|api|widget|schedule
    question = models.TextField()
    question_hash = models.CharField(max_length=64, db_index=True)
    output_type = models.CharField(max_length=32, blank=True)
    generated_expression = models.TextField(blank=True)
    prompt_hash = models.CharField(max_length=64, blank=True)
    response_hash = models.CharField(max_length=64, blank=True)
    prompt_text = models.TextField(blank=True)  # only if AUDIT_STORE_PROMPTS
    response_text = models.TextField(blank=True)
    answer_preview = models.CharField(max_length=500, blank=True)
    tokens_in = models.PositiveIntegerField(default=0)
    tokens_out = models.PositiveIntegerField(default=0)
    cost_estimate = models.FloatField(default=0.0)
    duration_ms = models.PositiveIntegerField(default=0)
    blocked = models.BooleanField(default=False, db_index=True)
    blocked_stage = models.CharField(max_length=32, blank=True)
    error_class = models.CharField(max_length=64, blank=True)
    error_detail = models.TextField(blank=True)
    session_id = models.CharField(max_length=64, blank=True, db_index=True)
    # Set by token-authenticated surfaces (MCP over HTTP); never the token itself.
    client_id = models.CharField(max_length=200, blank=True, db_index=True)
    token_subject = models.CharField(max_length=255, blank=True)
    # ``sub`` is unique only per issuer, so the issuer is kept beside it.
    token_issuer = models.CharField(max_length=255, blank=True)
    # The answer receipt (engine/receipt.py): the reading of the question the
    # answer took. None for blocked, cached and non-data answers.
    receipt = models.JSONField(null=True, blank=True)
    # Rows combined by each released aggregate over an aggregate-only field,
    # as primary keys only (engine/differencing.py). Set only when the scope
    # has a differencing_window; None otherwise and for blocked answers.
    aggregate_groups = models.JSONField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "ask log"
        indexes = [
            models.Index(fields=["scope", "created_at"], name="django_ask__scope_4cfb17_idx")
        ]

    def __str__(self) -> str:
        state = "blocked" if self.blocked else self.output_type or "ok"
        return f"[{self.scope}] {self.question[:60]} ({state})"

    @staticmethod
    def hash_text(text: str) -> str:
        return _hash(text)


class CertifiedQuestion(models.Model):
    """A human-approved question → frozen queryset expression.

    Matched questions replay the expression with zero LLM tokens. The
    validator and scope filters still gate every replay.
    """

    question = models.TextField()
    question_norm = models.CharField(max_length=64, db_index=True)
    expression = models.TextField()
    scope = models.CharField(max_length=100, db_index=True, blank=True)
    model_label = models.CharField(max_length=200, blank=True, db_index=True)
    language_hint = models.CharField(max_length=32, blank=True)
    schema_hash = models.CharField(max_length=64, db_index=True)
    active = models.BooleanField(default=True, db_index=True)
    watched = models.BooleanField(
        default=False,
        db_index=True,
        help_text="When True, periodic snapshots feed the anomaly sentinel.",
    )
    certified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="certified_questions",
    )
    source_log = models.ForeignKey(
        AskLog,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="certified_questions",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        verbose_name = "certified question"
        indexes = [
            models.Index(
                fields=["scope", "active", "question_norm"],
                name="django_ask__scope_a9f1c2_idx",
            )
        ]

    def __str__(self) -> str:
        state = "active" if self.active else "inactive"
        return f"{self.question[:60]} ({state})"

    @staticmethod
    def normalize_question(question: str) -> str:
        """Stable fingerprint for matching; lexical tokens sorted + hashed."""
        from .introspect.router import tokenize

        tokens = sorted(set(tokenize(question or "")))
        return _hash(" ".join(tokens)) if tokens else _hash((question or "").strip().lower())

    @classmethod
    def certify_from_log(
        cls,
        log: AskLog,
        *,
        user: Any = None,
        question: str | None = None,
        model_label: str = "",
    ) -> CertifiedQuestion:
        """Promote a successful AskLog into an active certified question."""
        from .introspect.schema import compute_schema_hash

        if log.blocked or not log.generated_expression:
            raise ValueError("Only successful queryset_expr logs can be certified.")
        q = (question or log.question or "").strip()
        return cls.objects.create(
            question=q,
            question_norm=cls.normalize_question(q),
            expression=log.generated_expression,
            scope=log.scope or "",
            model_label=model_label,
            schema_hash=compute_schema_hash(),
            certified_by=user,
            source_log=log,
            active=True,
        )


class MetricSnapshot(models.Model):
    """Periodic numeric sample of a watched certified question.

    Anomaly detection is pure math (z-score / percent change) — no LLM until
    a threshold trips and an alert sentence is narrated.
    """

    certified_question = models.ForeignKey(
        CertifiedQuestion,
        on_delete=models.CASCADE,
        related_name="snapshots",
    )
    value = models.FloatField()
    captured_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-captured_at"]
        verbose_name = "metric snapshot"
        indexes = [
            models.Index(
                fields=["certified_question", "captured_at"],
                name="django_ask__certifi_7f2a1b_idx",
            )
        ]

    def __str__(self) -> str:
        return f"{self.certified_question_id}={self.value} @ {self.captured_at}"
