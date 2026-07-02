"""Celery-beat driven scheduled asks -> webhook/Slack ([celery] extra).

Configure via::

    ASK_AI["SCHEDULES"] = [
        {"name": "daily-orders", "question": "how many orders yesterday?",
         "scope": "ops", "cron": "0 8 * * *",
         "webhook": "https://hooks.slack.com/services/..."},
    ]

Then include ``django_ask_ai.surfaces.schedules.build_beat_schedule()`` in
your Celery config, e.g. ``app.conf.beat_schedule.update(build_beat_schedule())``.
"""

from __future__ import annotations

import json
import urllib.request
from typing import Any

from ..conf import ask_settings

try:
    from celery import shared_task
except ImportError:  # celery is an optional extra

    def shared_task(*d_args: Any, **d_kwargs: Any):  # type: ignore[misc]
        import functools

        def wrap(fn: Any) -> Any:
            if d_kwargs.get("bind"):
                return functools.partial(fn, None)
            return fn

        return wrap


@shared_task(bind=True, max_retries=3, default_retry_delay=60)
def run_scheduled_ask(self: Any, name: str) -> None:
    schedule = next((s for s in ask_settings.SCHEDULES if s.get("name") == name), None)
    if schedule is None:
        return

    from ..engine.pipeline import Pipeline

    result = Pipeline().run(
        schedule["question"],
        user=None,
        scope=schedule.get("scope", "default"),
        surface="schedule",
    )
    webhook = schedule.get("webhook")
    if not webhook:
        return
    payload = {
        "text": f"*{name}*\nQ: {schedule['question']}\nA: {result.answer or '(blocked)'}",
        "name": name,
        "question": schedule["question"],
        "answer": result.answer,
        "blocked": result.blocked,
    }
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        webhook, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        urllib.request.urlopen(request, timeout=10)
    except Exception as exc:  # noqa: BLE001 - retried up to max_retries
        if hasattr(self, "retry"):
            raise self.retry(exc=exc) from exc


@shared_task(bind=True, max_retries=2, default_retry_delay=60)
def run_anomaly_watch(self: Any, name: str = "anomaly-watch") -> None:
    """Capture watched snapshots and optionally POST alerts to a webhook."""
    schedule = next(
        (s for s in ask_settings.SCHEDULES if s.get("name") == name),
        {"name": name, "type": "anomaly"},
    )
    from ..engine.anomaly import capture_snapshots, detect_anomalies, narrate_alert

    capture_snapshots(scope=schedule.get("scope"))
    alerts = detect_anomalies()
    webhook = schedule.get("webhook")
    if not webhook or not alerts:
        return
    narrate = bool(schedule.get("narrate"))
    lines = [narrate_alert(a) if narrate else a.message for a in alerts]
    payload = {
        "text": "*Ask AI anomaly watch*\n" + "\n".join(lines),
        "name": name,
        "alerts": [
            {
                "certified_id": a.certified_id,
                "question": a.question,
                "value": a.value,
                "z_score": a.z_score,
                "message": a.message,
            }
            for a in alerts
        ],
    }
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        webhook, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        urllib.request.urlopen(request, timeout=10)
    except Exception as exc:  # noqa: BLE001
        if hasattr(self, "retry"):
            raise self.retry(exc=exc) from exc


def build_beat_schedule() -> dict[str, Any]:
    """Translate ASK_AI["SCHEDULES"] into a celery beat_schedule dict."""
    try:
        from celery.schedules import crontab
    except ImportError as exc:  # pragma: no cover
        raise ImportError('Schedules require: pip install "django-ask-ai[celery]".') from exc

    beat: dict[str, Any] = {}
    for schedule in ask_settings.SCHEDULES:
        name = schedule["name"]
        minute, hour, day_of_month, month, day_of_week = str(
            schedule.get("cron", "0 8 * * *")
        ).split()
        task = (
            "django_ask_ai.surfaces.schedules.run_anomaly_watch"
            if schedule.get("type") == "anomaly"
            else "django_ask_ai.surfaces.schedules.run_scheduled_ask"
        )
        beat[f"ask-ai-{name}"] = {
            "task": task,
            "schedule": crontab(
                minute=minute,
                hour=hour,
                day_of_month=day_of_month,
                month_of_year=month,
                day_of_week=day_of_week,
            ),
            "args": [name],
        }
    return beat
