"""Anomaly sentinel — watch certified questions with zero-token math.

Flow:
1. ``capture_snapshots()`` replays each watched certified expression and
   stores a ``MetricSnapshot``.
2. ``detect_anomalies()`` computes z-score / percent-change against history.
3. Only when a threshold trips does an optional one-line LLM narration run.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class AnomalyAlert:
    certified_id: int
    question: str
    value: float
    baseline_mean: float
    baseline_stdev: float
    z_score: float
    percent_change: float
    message: str


def _scalar_to_float(payload: Any) -> float | None:
    if isinstance(payload, bool):
        return None
    if isinstance(payload, (int, float)):
        return float(payload)
    if isinstance(payload, dict):
        if "row_count" in payload:
            try:
                return float(payload["row_count"])
            except (TypeError, ValueError):
                return None
        # aggregate(v=...) style
        if len(payload) == 1:
            only = next(iter(payload.values()))
            try:
                return float(only) if only is not None else None
            except (TypeError, ValueError):
                return None
    return None


def capture_snapshot(certified: Any, *, scope: str | None = None) -> Any | None:
    """Replay one watched certified question and store a MetricSnapshot."""
    from ..engine.library import LibraryHit
    from ..engine.pipeline import AskResult, Pipeline
    from ..models import MetricSnapshot

    pipeline = Pipeline()
    hit = LibraryHit(
        expression=certified.expression,
        source="certified",
        name=str(certified.pk),
        description=certified.question[:120],
    )
    from ..context.scopes import build_scope

    resolved = build_scope(scope or certified.scope or "default")
    scratch = AskResult()
    try:
        pipeline._replay_library(
            scratch,
            hit,
            certified.question,
            resolved,
            None,
            None,
            False,
            True,
        )
    except Exception:  # noqa: BLE001
        return None
    value = _scalar_to_float(scratch.payload)
    if value is None:
        return None
    return MetricSnapshot.objects.create(certified_question=certified, value=value)


def capture_snapshots(*, scope: str | None = None) -> int:
    """Snapshot every active watched certified question. Returns count stored."""
    from ..models import CertifiedQuestion

    n = 0
    qs = CertifiedQuestion.objects.filter(active=True, watched=True)
    for row in qs.iterator():
        if capture_snapshot(row, scope=scope) is not None:
            n += 1
    return n


def detect_anomalies(
    *,
    z_threshold: float | None = None,
    min_samples: int | None = None,
    percent_threshold: float | None = None,
) -> list[AnomalyAlert]:
    """Pure-math anomaly scan over recent snapshots."""
    from ..conf import ask_settings
    from ..models import CertifiedQuestion, MetricSnapshot

    z_lim = float(
        z_threshold if z_threshold is not None else getattr(ask_settings, "ANOMALY_ZSCORE", 3.0)
    )
    min_n = int(
        min_samples if min_samples is not None else getattr(ask_settings, "ANOMALY_MIN_SAMPLES", 7)
    )
    pct_lim = float(
        percent_threshold
        if percent_threshold is not None
        else getattr(ask_settings, "ANOMALY_PERCENT_CHANGE", 2.0)
    )

    alerts: list[AnomalyAlert] = []
    watched = CertifiedQuestion.objects.filter(active=True, watched=True)
    for cq in watched:
        values = list(
            MetricSnapshot.objects.filter(certified_question=cq)
            .order_by("-captured_at")
            .values_list("value", flat=True)[: max(min_n + 1, 30)]
        )
        if len(values) < min_n + 1:
            continue
        latest = float(values[0])
        history = [float(v) for v in values[1 : min_n + 1]]
        mean = statistics.fmean(history)
        stdev = statistics.pstdev(history) if len(history) > 1 else 0.0
        z = 0.0 if stdev < 1e-9 else (latest - mean) / stdev
        pct = 0.0 if abs(mean) < 1e-9 else (latest - mean) / abs(mean)
        if abs(z) < z_lim and abs(pct) < pct_lim:
            continue
        direction = "up" if latest > mean else "down"
        factor = abs(latest / mean) if abs(mean) > 1e-9 else float("inf")
        if math.isfinite(factor) and factor >= 1:
            msg = (
                f"{cq.question}: {latest:g} is {factor:.1f}× the "
                f"{len(history)}-sample average ({mean:g})."
            )
        else:
            msg = (
                f"{cq.question}: latest {latest:g} vs average {mean:g} "
                f"(z={z:.1f}, {direction})."
            )
        alerts.append(
            AnomalyAlert(
                certified_id=cq.pk,
                question=cq.question,
                value=latest,
                baseline_mean=mean,
                baseline_stdev=stdev,
                z_score=z,
                percent_change=pct,
                message=msg,
            )
        )
    return alerts


def narrate_alert(alert: AnomalyAlert, *, language: str = "en") -> str:
    """Optional one-sentence LLM narration; falls back to the math message."""
    try:
        from ..providers.router import complete_for_task

        response, _alias = complete_for_task(
            "format",
            system="You write one short business alert sentence. Facts only.",
            user=f"Language: {language}\n{alert.message}",
            max_tokens=80,
        )
        cleaned = (getattr(response, "text", None) or str(response) or "").strip()
        return cleaned or alert.message
    except Exception:  # noqa: BLE001 - narration is best-effort
        return alert.message
