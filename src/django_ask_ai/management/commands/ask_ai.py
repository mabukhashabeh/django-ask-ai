"""manage.py ask_ai — REPL and one-shot question surface.

Exit codes: 0 ok, 3 blocked, 4 provider failure.
"""

from __future__ import annotations

import json
import sys
from typing import Any

from django.core.management.base import BaseCommand

EXIT_OK = 0
EXIT_BLOCKED = 3
EXIT_PROVIDER = 4


class Command(BaseCommand):
    help = "Ask your project questions in plain language."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("question", nargs="?", default=None)
        parser.add_argument("--scope", default=None, help="Scope name override.")
        parser.add_argument("--json", action="store_true", help="JSON output (one-shot).")
        parser.add_argument("--show-qs", action="store_true", help="Show validated queryset expr.")
        parser.add_argument("--doctor", action="store_true", help="Check providers/settings/graph.")
        parser.add_argument("--rediscover", action="store_true", help="Rebuild schema caches.")

    def handle(self, *args: Any, **options: Any) -> None:
        if options["doctor"]:
            sys.exit(self._doctor())
        if options["rediscover"]:
            from django_ask_ai.introspect.schema import invalidate_schema_cache

            invalidate_schema_cache()
            self.stdout.write(self.style.SUCCESS("Schema caches rebuilt."))
            sys.exit(EXIT_OK)

        if options["question"]:
            sys.exit(self._one_shot(options))
        self._repl(options)

    # -- one-shot ----------------------------------------------------------

    def _one_shot(self, options: dict[str, Any]) -> int:
        result = self._ask(options["question"], options)
        if options["json"]:
            payload = result.to_public_dict()
            payload["scope"] = result.scope
            if options["show_qs"]:
                payload["queryset_expr"] = result.generated_expression
            self.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            self._print_result(result, options)
        if result.blocked:
            error_trace = next((t for t in result.traces if t.stage == "error"), None)
            if error_trace and "Provider" in error_trace.detail.get("error_class", ""):
                return EXIT_PROVIDER
            return EXIT_BLOCKED
        return EXIT_OK

    # -- REPL ---------------------------------------------------------------

    def _repl(self, options: dict[str, Any]) -> None:
        try:
            import readline  # noqa: F401 - enables history/editing
        except ImportError:
            pass

        scope = options["scope"]
        show_qs = options["show_qs"]
        self.stdout.write(self.style.MIGRATE_HEADING("ask-ai REPL — type 'help' for commands."))
        while True:
            try:
                line = input(f"ask({scope or 'auto'})> ").strip()
            except (EOFError, KeyboardInterrupt):
                self.stdout.write("")
                break
            if not line:
                continue
            if line in ("exit", "quit"):
                break
            if line == "help":
                self.stdout.write(
                    "commands: help | models | scope <name> | --show-qs | exit\n"
                    "anything else is asked as a question."
                )
                continue
            if line == "models":
                self._print_models(scope)
                continue
            if line.startswith("scope "):
                scope = line.split(None, 1)[1].strip()
                self.stdout.write(f"scope set to {scope!r}")
                continue
            if line == "--show-qs":
                show_qs = not show_qs
                self.stdout.write(f"show-qs {'on' if show_qs else 'off'}")
                continue
            result = self._ask(line, {"scope": scope})
            self._print_result(result, {"show_qs": show_qs})

    # -- helpers ------------------------------------------------------------

    def _ask(self, question: str, options: dict[str, Any]) -> Any:
        from django_ask_ai.engine.pipeline import Pipeline

        return Pipeline().run(question, user=None, scope=options.get("scope"), surface="repl")

    def _print_result(self, result: Any, options: dict[str, Any]) -> None:
        if result.blocked:
            self.stdout.write(self.style.WARNING(result.answer or "Blocked."))
        else:
            self.stdout.write(result.answer or "(no answer)")
        if options.get("show_qs") and result.generated_expression:
            self.stdout.write(self.style.HTTP_INFO(f"  qs: {result.generated_expression}"))

    def _print_models(self, scope_name: str | None) -> None:
        from django_ask_ai.context.scopes import build_scope

        scope = build_scope(scope_name or "default")
        for info in scope.visible_index():
            self.stdout.write(f"  {info.one_liner}")

    def _doctor(self) -> int:
        from django_ask_ai.conf import ask_settings
        from django_ask_ai.exceptions import AskConfigError
        from django_ask_ai.introspect.schema import build_tier0_index, compute_schema_hash
        from django_ask_ai.providers.router import get_provider

        ok = True
        try:
            ask_settings.validate()
            self.stdout.write(self.style.SUCCESS("settings: valid"))
        except AskConfigError as exc:
            self.stdout.write(self.style.ERROR(f"settings: {exc}"))
            ok = False

        for alias in ask_settings.BACKENDS:
            try:
                provider = get_provider(alias)
                healthy = provider.health()
                style = self.style.SUCCESS if healthy else self.style.ERROR
                self.stdout.write(
                    style(
                        f"backend {alias!r} ({provider.name}): "
                        f"{'ok' if healthy else 'unreachable'}"
                    )
                )
                ok = ok and healthy
            except Exception as exc:  # noqa: BLE001
                self.stdout.write(self.style.ERROR(f"backend {alias!r}: {exc}"))
                ok = False

        index = build_tier0_index()
        self.stdout.write(
            self.style.SUCCESS(f"schema: {len(index)} models, hash {compute_schema_hash()[:12]}")
        )
        scopes = ask_settings.SCOPES
        self.stdout.write(f"scopes: {', '.join(sorted(scopes))}")

        from pathlib import Path

        from django_ask_ai.context.business import get_metrics
        from django_ask_ai.context.providers import get_providers
        from django_ask_ai.engine.library import drifted_certified_count
        from django_ask_ai.models import CertifiedQuestion

        metrics = get_metrics()
        self.stdout.write(f"metrics: {len(metrics)} governed definition(s)")
        certified_n = CertifiedQuestion.objects.filter(active=True).count()
        drifted = drifted_certified_count()
        if drifted:
            self.stdout.write(
                self.style.WARNING(
                    f"certified: {certified_n} active, {drifted} drifted (schema changed)"
                )
            )
            ok = False
        else:
            self.stdout.write(self.style.SUCCESS(f"certified: {certified_n} active, 0 drifted"))

        docs = list(ask_settings.CONTEXT_DOCS or [])
        if not docs:
            self.stdout.write("docs: none configured (CONTEXT_DOCS)")
        else:
            missing = [str(p) for p in docs if not Path(p).exists()]
            if missing:
                self.stdout.write(self.style.WARNING(f"docs: missing files: {missing}"))
                ok = False
            else:
                self.stdout.write(self.style.SUCCESS(f"docs: {len(docs)} file(s) readable"))

        try:
            providers = get_providers()
            names = [getattr(p, "name", type(p).__name__) for p in providers]
            if names:
                self.stdout.write(self.style.SUCCESS(f"knowledge providers: {', '.join(names)}"))
            else:
                self.stdout.write(
                    "knowledge providers: none (LocalDocs auto-adds with CONTEXT_DOCS)"
                )
        except Exception as exc:  # noqa: BLE001
            self.stdout.write(self.style.ERROR(f"knowledge providers: {exc}"))
            ok = False

        watched = CertifiedQuestion.objects.filter(active=True, watched=True).count()
        self.stdout.write(f"anomaly watches: {watched} certified question(s)")

        self.stdout.write(
            "hint: map Django Groups to scope names (e.g. create a Group named "
            "'support' and assign users) to grant non-developers access."
        )
        return EXIT_OK if ok else EXIT_PROVIDER
