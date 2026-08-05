"""Capture metric snapshots and report anomalies for watched questions."""

from __future__ import annotations

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Snapshot watched certified questions and print anomaly alerts."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--capture-only",
            action="store_true",
            help="Only store snapshots; skip detection.",
        )
        parser.add_argument(
            "--detect-only",
            action="store_true",
            help="Only run detection against existing snapshots.",
        )
        parser.add_argument(
            "--narrate",
            action="store_true",
            help="Optionally ask the format model for a one-line alert sentence.",
        )
        parser.add_argument(
            "--scope",
            default="",
            help="Scope override when replaying watched questions.",
        )

    def handle(self, *args, **options) -> None:
        from django_ask_ai.engine.anomaly import (
            capture_snapshots,
            detect_anomalies,
            narrate_alert,
        )

        scope = options.get("scope") or None
        if not options["detect_only"]:
            n = capture_snapshots(scope=scope)
            self.stdout.write(self.style.SUCCESS(f"captured {n} snapshot(s)"))
        if options["capture_only"]:
            return
        alerts = detect_anomalies()
        if not alerts:
            self.stdout.write(self.style.SUCCESS("anomalies: none"))
            return
        for alert in alerts:
            text = narrate_alert(alert) if options["narrate"] else alert.message
            self.stdout.write(self.style.WARNING(text))
        self.stdout.write(self.style.WARNING(f"anomalies: {len(alerts)}"))
