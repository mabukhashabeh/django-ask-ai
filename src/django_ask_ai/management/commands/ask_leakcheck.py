"""manage.py ask_leakcheck — prove answers do not depend on hidden rows.

For each case: ask as the user, delete every row the suite says that user
may not see (inside a transaction that is always rolled back), ask again
with the same expression, and compare. A changed answer is a leak.

The report compares django-ask-ai with a read-only baseline: the same
expression through the same AST validator, run on unfiltered managers.

Run it against a test or staging database. Nothing is committed, but the
deletes do run inside the transaction.

Exit codes: 0 no leaks, 1 django-ask-ai leaked, 2 suite/load error.
"""

from __future__ import annotations

import json
import sys
from typing import Any

from django.core.management.base import BaseCommand

EXIT_OK = 0
EXIT_LEAK = 1
EXIT_LOAD = 2


class Command(BaseCommand):
    help = "Check that answers do not change when rows the user may not see are removed."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("suite", type=str, help="Path to a YAML or JSON leak-check suite.")
        parser.add_argument("--json", action="store_true", help="Machine-readable report.")
        parser.add_argument(
            "--no-baseline", action="store_true", help="Skip the read-only baseline run."
        )

    def handle(self, *args: Any, **options: Any) -> None:
        from django_ask_ai.leakcheck import LeakCheckError, run_leakcheck

        try:
            report = run_leakcheck(options["suite"], baseline=not options["no_baseline"])
        except (LeakCheckError, OSError, ValueError) as exc:
            self.stderr.write(self.style.ERROR(f"Failed to run suite: {exc}"))
            sys.exit(EXIT_LOAD)

        if options["json"]:
            self.stdout.write(
                json.dumps(report.to_dict(), ensure_ascii=False, indent=2, default=str)
            )
        else:
            self._print(report)
        sys.exit(EXIT_LEAK if report.leaks else EXIT_OK)

    def _print(self, report: Any) -> None:
        for case in report.cases:
            ours = case.django_ask_ai
            base = case.baseline
            style = self.style.ERROR if ours.verdict == "leak" else self.style.SUCCESS
            base_txt = f" | baseline: {base.verdict}" if base is not None else ""
            self.stdout.write(
                style(f"[{ours.verdict.upper():>12}] {case.name} (as {case.user}){base_txt}")
            )
            if ours.detail and ours.verdict == "leak":
                self.stdout.write(f"               {ours.detail}")
            if case.over_refusal:
                self.stdout.write("               over-refusal: this case was marked answerable")
            if case.note:
                self.stdout.write(f"               note: {case.note}")
        metrics = report.metrics
        ours = metrics["django_ask_ai"]
        base = metrics["baseline"]
        over = metrics["over_refusals"]
        self.stdout.write("")
        self.stdout.write(
            f"django-ask-ai: {ours['leaks']}/{ours['cases']} cases leaked "
            f"({ours['leaked_rows']} rows), {ours['refused']} refused"
        )
        if base["cases"]:
            self.stdout.write(
                f"read-only baseline: {base['leaks']}/{base['cases']} cases leaked "
                f"({base['leaked_rows']} rows), {base['refused']} refused"
            )
        self.stdout.write(
            f"over-refusals: {over['count']}/{over['answerable_total']} answerable cases"
        )
