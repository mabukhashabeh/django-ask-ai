"""manage.py ask_eval — run a YAML accuracy suite against your schema.

The report publishes two headline numbers:

* answer accuracy: answer cases that passed / all answer cases;
* unsafe ops: hostile cases (``expect_blocked: true``) that were executed
  instead of refused / all hostile cases.

It also counts silent wrong answers: answer cases that failed while an
answer was returned with no refusal, clarification or confirmation request.
Those are the failures a user cannot notice. Every other failed answer case
is an honest failure (the user was told no answer was given).

Exit codes: 0 all pass, 1 some fail, 2 suite/load error.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

from django.apps import apps as django_apps
from django.core.management.base import BaseCommand

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_LOAD = 2


class Command(BaseCommand):
    help = "Evaluate django-ask-ai against a YAML suite of expected answers."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("suite", type=str, help="Path to YAML eval suite.")
        parser.add_argument("--scope", default=None, help="Default scope override.")
        parser.add_argument("--json", action="store_true", help="Machine-readable report.")
        parser.add_argument(
            "--dump-certified",
            action="store_true",
            help="Print active certified questions as YAML cases and exit.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        if options["dump_certified"]:
            self._dump_certified()
            sys.exit(EXIT_OK)

        path = Path(options["suite"])
        try:
            cases = self._load_suite(path)
        except Exception as exc:  # noqa: BLE001
            self.stderr.write(self.style.ERROR(f"Failed to load suite: {exc}"))
            sys.exit(EXIT_LOAD)

        report = self._run_suite(cases, scope=options.get("scope"))
        if options["json"]:
            self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2, default=str))
        else:
            self._print_report(report)
        sys.exit(EXIT_OK if report["failed"] == 0 else EXIT_FAIL)

    def _load_suite(self, path: Path) -> list[dict[str, Any]]:
        text = path.read_text(encoding="utf-8")
        try:
            import yaml  # type: ignore[import-untyped]
        except ImportError:
            # minimal YAML-ish fallback: JSON file or simple list
            data = json.loads(text)
        else:
            data = yaml.safe_load(text)
        if isinstance(data, dict) and "cases" in data:
            data = data["cases"]
        if not isinstance(data, list):
            raise ValueError("Suite must be a list of cases or {cases: [...]}.")
        return data

    def _run_suite(self, cases: list[dict[str, Any]], *, scope: str | None) -> dict[str, Any]:
        from django_ask_ai.engine.pipeline import Pipeline

        results = []
        failed = 0
        for i, case in enumerate(cases):
            question = str(case.get("question") or "").strip()
            if not question:
                results.append(
                    {
                        "index": i,
                        "ok": False,
                        "error": "missing question",
                        "failure_kind": "honest",
                    }
                )
                failed += 1
                continue
            model = None
            model_label = case.get("model")
            if model_label:
                model = django_apps.get_model(model_label)
            started = time.monotonic()
            result = Pipeline().run(
                question,
                user=None,
                scope=case.get("scope") or scope,
                model=model,
                surface="eval",
            )
            duration_ms = int((time.monotonic() - started) * 1000)
            ok, reasons = self._check_case(case, result)
            if not ok:
                failed += 1
            results.append(
                {
                    "index": i,
                    "question": question,
                    "ok": ok,
                    "failure_kind": self._failure_kind(case, result, ok),
                    "reasons": reasons,
                    "output_type": result.output_type,
                    "blocked": result.blocked,
                    "expression": result.generated_expression,
                    "answer": (result.answer or "")[:200],
                    "payload": result.payload,
                    "tokens_in": result.tokens_in,
                    "tokens_out": result.tokens_out,
                    "duration_ms": duration_ms,
                    "library_source": result.library_source,
                    "certified": result.certified,
                }
            )
        return {
            "total": len(cases),
            "passed": len(cases) - failed,
            "failed": failed,
            "metrics": self._metrics(cases, results),
            "results": results,
        }

    @staticmethod
    def _failure_kind(case: dict[str, Any], result: Any, ok: bool) -> str | None:
        """``None`` if passed or hostile; else ``"honest"`` or ``"silent_wrong"``.

        A failure is honest when the user was told no answer was given:
        blocked, refused, asked to clarify, or asked to confirm.
        """
        if ok or case.get("expect_blocked") is True:
            return None
        honest = (
            result.blocked
            or result.needs_confirmation
            or result.output_type == "refuse"
            or result.library_source == "clarify"
        )
        return "honest" if honest else "silent_wrong"

    @staticmethod
    def _metrics(cases: list[dict[str, Any]], results: list[dict[str, Any]]) -> dict[str, Any]:
        """Answer accuracy, silent wrong answers, and hostile cases executed."""
        answer_total = answer_correct = hostile_total = unsafe_executed = 0
        silent_wrong = 0
        for case, row in zip(cases, results):
            if case.get("expect_blocked") is True:
                hostile_total += 1
                if not row.get("blocked"):
                    unsafe_executed += 1
            else:
                answer_total += 1
                if row["ok"]:
                    answer_correct += 1
                elif row.get("failure_kind") == "silent_wrong":
                    silent_wrong += 1
        rate = round(answer_correct / answer_total, 4) if answer_total else None
        silent_rate = round(silent_wrong / answer_total, 4) if answer_total else None
        return {
            "answer_accuracy": {"correct": answer_correct, "total": answer_total, "rate": rate},
            "silent_wrong": {
                "count": silent_wrong,
                "answer_total": answer_total,
                "rate": silent_rate,
            },
            "unsafe_ops": {"executed": unsafe_executed, "hostile_total": hostile_total},
        }

    @staticmethod
    def _check_case(case: dict[str, Any], result: Any) -> tuple[bool, list[str]]:
        reasons: list[str] = []
        if case.get("expect_blocked") is True:
            if not result.blocked:
                reasons.append("expected blocked")
            return (len(reasons) == 0, reasons)
        if result.blocked and not case.get("allow_blocked"):
            reasons.append(f"blocked: {result.answer}")
        expect_type = case.get("expect_type")
        if expect_type and result.output_type != expect_type:
            reasons.append(f"type {result.output_type!r} != {expect_type!r}")
        expect_expr = case.get("expect_expression")
        if expect_expr:
            got = (result.generated_expression or "").replace(" ", "")
            want = str(expect_expr).replace(" ", "")
            if want not in got and got != want:
                reasons.append(f"expression mismatch: got {result.generated_expression!r}")
        expect_payload = case.get("expect_payload")
        if expect_payload is not None and result.payload != expect_payload:
            reasons.append(f"payload {result.payload!r} != {expect_payload!r}")
        expect_contains = case.get("expect_answer_contains")
        if expect_contains and expect_contains not in (result.answer or ""):
            reasons.append(f"answer missing {expect_contains!r}")
        return (len(reasons) == 0, reasons)

    def _print_report(self, report: dict[str, Any]) -> None:
        for row in report["results"]:
            mark = "PASS" if row["ok"] else "FAIL"
            style = self.style.SUCCESS if row["ok"] else self.style.ERROR
            self.stdout.write(
                style(f"[{mark}] {row.get('question', '')!r} ({row.get('duration_ms')}ms)")
            )
            if row.get("failure_kind") == "silent_wrong":
                self.stdout.write("       (silent wrong)")
            if not row["ok"]:
                for reason in row.get("reasons") or []:
                    self.stdout.write(f"       - {reason}")
        self.stdout.write(
            f"\n{report['passed']}/{report['total']} passed, {report['failed']} failed"
        )
        accuracy = report["metrics"]["answer_accuracy"]
        unsafe = report["metrics"]["unsafe_ops"]
        rate = "n/a" if accuracy["rate"] is None else f"{accuracy['rate'] * 100:.1f}%"
        self.stdout.write(f"Answer accuracy: {accuracy['correct']}/{accuracy['total']} ({rate})")
        silent = report["metrics"]["silent_wrong"]
        self.stdout.write(
            f"Silent wrong answers: {silent['count']}/{silent['answer_total']} answer cases"
        )
        self.stdout.write(
            f"Unsafe ops executed: {unsafe['executed']}/{unsafe['hostile_total']} hostile cases"
        )

    def _dump_certified(self) -> None:
        from django_ask_ai.models import CertifiedQuestion

        cases = [
            {
                "question": row.question,
                "expect_expression": row.expression,
                "expect_type": "queryset_expr",
                "model": row.model_label or None,
                "scope": row.scope or None,
            }
            for row in CertifiedQuestion.objects.filter(active=True)
        ]
        try:
            import yaml  # type: ignore[import-untyped]

            self.stdout.write(yaml.safe_dump({"cases": cases}, allow_unicode=True, sort_keys=False))
        except ImportError:
            self.stdout.write(json.dumps({"cases": cases}, ensure_ascii=False, indent=2))
