"""The 6-stage pipeline — single source of truth for every surface.

Stages: scope resolution -> context build -> join pathfinding -> LLM
translate -> validation & guardrails -> format. Each stage appends a
StageTrace; the whole run is audited into AskLog.
"""

from __future__ import annotations

import ast
import re
import time
from dataclasses import dataclass, field
from typing import Any

from django.db.models import QuerySet

from ..conf import ask_settings
from ..context.builder import BuiltContext, ContextReport, build_context
from ..context.scopes import ResolvedScope, resolve_scope_for_user
from ..exceptions import (
    AskError,
    AskOutputError,
    AskRoutingError,
    AskValidationError,
)
from ..introspect.graph import expand_allowed_paths, find_join_paths
from ..introspect.schema import compute_schema_hash, render_tier1
from ..providers.router import complete_for_task
from . import guardrails
from .outputs import OUTPUT_JSON_SCHEMA, TypedOutput, parse_typed_output
from .prompts import get_prompts
from .receipt import AnswerReceipt, build_receipt
from .validator import QuerysetValidator


@dataclass
class StageTrace:
    stage: str
    detail: dict[str, Any] = field(default_factory=dict)
    duration_ms: int = 0
    ok: bool = True


@dataclass
class AskResult:
    answer: str | None = None
    queryset: QuerySet | None = None
    output_type: str = ""
    generated_expression: str = ""
    explanation: str = ""
    payload: Any = None
    chart: dict[str, Any] | None = None
    traces: list[StageTrace] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    cost_estimate: float = 0.0
    duration_ms: int = 0
    blocked: bool = False
    blocked_stage: str = ""
    cached: bool = False
    certified: bool = False
    library_source: str = ""  # certified|metric|definition|knowledge|""
    audit_id: int | None = None
    scope: str = ""
    intent: str = ""  # data|knowledge|decision|structure
    citations: list[dict[str, str]] = field(default_factory=list)
    follow_ups: list[str] = field(default_factory=list)  # Why? drill-downs
    needs_confirmation: bool = False
    # what the query behind the answer counted (see engine/receipt.py)
    receipt: AnswerReceipt | None = None
    # rows behind released policy aggregates, for AskLog only (engine/differencing.py)
    aggregate_groups: list[dict[str, Any]] | None = field(default=None, repr=False)

    def to_public_dict(self) -> dict[str, Any]:
        """Envelope for API/widget responses (no internals)."""
        payload: dict[str, Any] = {
            "answer": self.answer,
            "output_type": self.output_type,
            "blocked": self.blocked,
            "cached": self.cached,
            "certified": self.certified,
            "duration_ms": self.duration_ms,
        }
        if self.chart is not None:
            payload["chart"] = self.chart
        if self.library_source:
            payload["library_source"] = self.library_source
        if self.intent:
            payload["intent"] = self.intent
        if self.citations:
            payload["citations"] = self.citations
        if self.follow_ups:
            payload["follow_ups"] = list(self.follow_ups)
        if self.needs_confirmation:
            payload["needs_confirmation"] = True
        if self.receipt is not None and not self.blocked:
            payload["receipt"] = self.receipt.to_dict()
        return payload


class Pipeline:
    """Stateless orchestrator; instantiate per question."""

    def __init__(self) -> None:
        self.prompts = get_prompts(str(ask_settings.PROMPT_VERSION))

    # -- public entry ------------------------------------------------------

    def run(
        self,
        question: str,
        *,
        user: Any = None,
        scope: str | None = None,
        model: type | None = None,
        instance: Any = None,
        return_qs: bool = False,
        surface: str = "code",
        session: Any = None,
        inspector: bool = False,
        confirm: bool = False,
        audit_context: Any = None,
        agent_profile: str | None = None,
    ) -> AskResult:
        started = time.monotonic()
        result = AskResult()
        kb_snippets: list[Any] = []
        resolved: ResolvedScope | None = None
        self._confirm = confirm
        self._audit_context = audit_context
        try:
            resolved = self._stage(result, "scope", self._resolve_scope, user, scope, agent_profile)
            result.scope = resolved.name
            if ask_settings.AUDIT and ask_settings.AUDIT_REQUIRED:
                # Fail closed: no reachable audit log, no data read.
                result.blocked_stage = "audit"
                self._stage(result, "audit", _probe_audit)
                result.blocked_stage = ""

            from .intent import classify_intent, needs_knowledge_base
            from .normalize import (
                choice_vocab_from_scope,
                entity_nouns_from_scope,
                normalize_question,
            )

            # Scope choice values + model nouns — host vocabulary, not package hardcoding.
            choice_vocab = choice_vocab_from_scope(resolved)
            entity_nouns = entity_nouns_from_scope(resolved)
            question = normalize_question(
                question,
                model=model,
                choice_vocab=choice_vocab,
            )
            result.intent = classify_intent(
                question,
                model=model,
                entity_nouns=entity_nouns,
                choice_vocab=choice_vocab,
            )

            cached = self._check_cache(result, resolved, question)
            if cached is not None:
                return self._finish(result, question, user, surface, started)

            # Jira / docs / MCP — only for knowledge & decision (never pure data)
            from .intent import looks_quantitative

            if needs_knowledge_base(result.intent) and not looks_quantitative(question):
                kb_snippets = self._stage(
                    result,
                    "knowledge",
                    self._search_knowledge,
                    question,
                    resolved.name,
                    result.intent,
                )
                from ..context.providers import snippets_to_citations

                result.citations = snippets_to_citations(kb_snippets)

            # Opaque noise ("PAL", "???") → deterministic English/Arabic clarify
            # from schema topics. Skips free-model refuse that invents Spanish.
            from .clarify import clarify_answer, is_opaque_question

            if is_opaque_question(question) and instance is None and not return_qs:
                result.output_type = "refuse"
                result.answer = clarify_answer(question, resolved)
                result.payload = result.answer
                result.library_source = "clarify"
                return self._finish(result, question, user, surface, started)

            # Writes never reach the LLM — refuse in code (no ORM tips in prose).
            from .intent import is_write_request

            if is_write_request(question) and instance is None:
                from ..exceptions import AskWriteIntentError

                refusal = AskWriteIntentError(matched_pattern="write_intent")
                result.output_type = "refuse"
                result.blocked = True
                result.blocked_stage = "write_intent"
                result.answer = refusal.user_message
                result.payload = None
                result.library_source = "guardrail"
                # audit the refusal like any other block (AskLog.error_class)
                result.traces.append(
                    StageTrace(
                        stage="error",
                        ok=False,
                        detail={
                            "error_class": type(refusal).__name__,
                            "detail": "Write intent detected in the question.",
                        },
                    )
                )
                return self._finish(result, question, user, surface, started)

            # zero-token path: temporal day counts before metrics (so
            # "how many orders today" is not stolen by a "how many orders" alias)
            library_hit = self._stage(
                result, "temporal", self._match_temporal, question, resolved, model
            )
            if library_hit is None:
                library_hit = self._stage(
                    result, "library", self._match_library, question, resolved, model
                )
            if library_hit is None:
                library_hit = self._stage(
                    result, "period", self._match_period, question, resolved, model
                )
            if library_hit is None:
                library_hit = self._stage(
                    result, "breakdown", self._match_breakdown, question, resolved, model
                )
            if library_hit is not None:
                self._replay_library(
                    result,
                    library_hit,
                    question,
                    resolved,
                    model,
                    user,
                    return_qs,
                    confirm,
                )
                if result.needs_confirmation:
                    return self._finish(result, question, user, surface, started)
                if not (return_qs and result.queryset is not None):
                    self._stage(result, "format", self._format_library, question, result)
                    self._cache_aggregate(result, resolved, question)
                # Metric/temporal/certified answers are numbers — do not bolt on
                # handbook Sources (that made demos look like doc dumps).
                if result.intent in {"knowledge", "decision"} and result.library_source in {
                    "definition",
                    "knowledge",
                    "decision",
                }:
                    self._attach_kb(result, kb_snippets)
                self._attach_follow_ups(result, question, model)
                return self._finish(result, question, user, surface, started)

            # zero-token definitions from ask_business / rules / glossary
            # skip when explaining a single record (ask_about)
            definition = None
            if instance is None:
                definition = self._stage(
                    result, "definition", self._match_definition, question, model
                )
            if definition:
                result.output_type = "prose_answer"
                result.answer = definition
                result.payload = definition
                result.library_source = "definition"
                self._attach_kb(result, kb_snippets)
                return self._finish(result, question, user, surface, started)

            # structure: relations map, or schema for an anchored / named model
            if result.intent == "structure" and instance is None and not return_qs:
                low = question.lower()
                wants_relations = any(
                    m in low
                    for m in (
                        "relation",
                        "relationship",
                        "related",
                        "foreign key",
                        "how do models",
                        "looks like",
                        "structure of",
                        "project structure",
                        "between",
                        "many-to",
                        "one-to",
                        "العلاقات",
                    )
                )
                structure_model = model or self._model_named_in_question(question, resolved)
                if wants_relations or structure_model is None:
                    from .definitions import relation_between, relations_overview

                    infos = list(resolved.visible_index())
                    overview = relation_between(question, infos) or relations_overview(infos)
                    result.output_type = "prose_answer"
                    result.answer = overview
                    result.payload = overview
                    result.library_source = "structure"
                    return self._finish(result, question, user, surface, started)
                anchor = f"{structure_model._meta.app_label}.{structure_model.__name__}"
                output = TypedOutput(
                    type="schema_lookup",
                    value=anchor,
                    explanation="Answered from model metadata.",
                )
                result.output_type = output.type
                result.explanation = output.explanation
                result.library_source = "structure"
                allowed_models, allowed_paths, _join = self._stage(
                    result,
                    "pathfind",
                    self._pathfind,
                    resolved,
                    BuiltContext(
                        text="",
                        matched_models=list(resolved.visible_index()),
                        report=ContextReport(),
                    ),
                    structure_model,
                )
                self._stage(
                    result,
                    "execute",
                    self._execute,
                    output,
                    resolved,
                    allowed_models,
                    allowed_paths,
                    user,
                    result,
                    return_qs,
                    question,
                    structure_model,
                    self._confirm,
                )
                self._stage(result, "format", self._format, question, result, resolved)
                return self._finish(result, question, user, surface, started)

            # knowledge ask with KB hits but no local definition — answer from sources
            # Never dump docs for quantitative asks (those must hit ORM / metrics).
            if (
                result.intent == "knowledge"
                and kb_snippets
                and instance is None
                and not return_qs
                and not looks_quantitative(question)
            ):
                from ..context.providers import merge_answer_with_kb

                result.output_type = "prose_answer"
                result.library_source = "knowledge"
                result.answer = merge_answer_with_kb("", kb_snippets)
                result.payload = result.answer
                return self._finish(result, question, user, surface, started)

            # decision dual-path: gather supporting metric numbers, then KB
            if result.intent == "decision" and instance is None and not return_qs:
                support = self._stage(
                    result,
                    "decision_metrics",
                    self._decision_metric_answers,
                    question,
                    resolved,
                    model,
                    user,
                    confirm,
                )
                if support and support.get("needs_confirmation"):
                    result.needs_confirmation = True
                    result.blocked = True
                    result.blocked_stage = "confirm"
                    result.answer = support.get("answer") or (
                        "This query needs confirmation before running."
                    )
                    result.output_type = "refuse"
                    return self._finish(result, question, user, surface, started)
                if support and support.get("lines"):
                    from ..context.providers import merge_answer_with_kb

                    numbers = "Numbers:\n" + "\n".join(support["lines"])
                    result.output_type = "prose_answer"
                    result.library_source = "decision"
                    result.payload = support.get("payloads")
                    result.answer = merge_answer_with_kb(numbers, kb_snippets)
                    result.citations = result.citations or []
                    self._attach_follow_ups(result, question, model)
                    return self._finish(result, question, user, surface, started)

            context = self._stage(
                result,
                "context",
                self._build_context,
                question,
                resolved,
                model,
                instance,
                session,
                result.intent,
                user,
            )
            # Decision asks: feed KB into the translate prompt (not for pure data).
            if kb_snippets and result.intent == "decision":
                from ..context.providers import render_snippets_block

                block = render_snippets_block(kb_snippets)
                if block:
                    context = BuiltContext(
                        text=f"{context.text}\n\n{block}".strip(),
                        matched_models=context.matched_models,
                        report=context.report,
                    )
            allowed_models, allowed_paths, join_note = self._stage(
                result, "pathfind", self._pathfind, resolved, context, model
            )
            output = self._stage(
                result,
                "translate",
                self._translate,
                question,
                resolved,
                context,
                join_note,
                session,
            )
            output = self._ground_to_metadata(output, model, context, question, surface, instance)
            result.output_type = output.type
            result.explanation = output.explanation

            try:
                self._stage(
                    result,
                    "execute",
                    self._execute,
                    output,
                    resolved,
                    allowed_models,
                    allowed_paths,
                    user,
                    result,
                    return_qs,
                    question,
                    model,
                    self._confirm,
                )
            except AskValidationError as exc:
                # one self-repair round: show the model its own error
                output = self._stage(
                    result,
                    "repair",
                    self._repair_translate,
                    question,
                    resolved,
                    context,
                    join_note,
                    output,
                    exc,
                )
                output = self._ground_to_metadata(
                    output, model, context, question, surface, instance
                )
                result.output_type = output.type
                result.explanation = output.explanation
                self._stage(
                    result,
                    "execute",
                    self._execute,
                    output,
                    resolved,
                    allowed_models,
                    allowed_paths,
                    user,
                    result,
                    return_qs,
                    question,
                    model,
                    self._confirm,
                )
            if not (return_qs and result.queryset is not None):
                self._stage(result, "format", self._format, question, result, resolved)
            # Data answers are numbers/rows — Sources handbook dumps feel "dummy"
            if result.intent in {"knowledge", "decision"}:
                self._attach_kb(result, kb_snippets)
            self._attach_follow_ups(result, question, model)
        except AskError as exc:
            from ..exceptions import AskConfirmError
            from .clarify import clarify_answer
            from .language import dominant_script, same_script

            result.blocked = True
            result.blocked_stage = result.blocked_stage or (
                result.traces[-1].stage if result.traces else "scope"
            )
            if isinstance(exc, AskConfirmError):
                result.needs_confirmation = True
                result.blocked_stage = "confirm"
                result.cost_estimate = float(exc.estimated_cost or 0.0)
            # Production UX: never ship raw validator English to Arabic asks.
            answer = exc.user_message
            if resolved is not None and (
                (isinstance(exc, AskValidationError) and dominant_script(question) == "arabic")
                or not same_script(question, answer)
            ):
                answer = clarify_answer(question, resolved)
            result.answer = answer
            result.output_type = result.output_type or "refuse"
            result.traces.append(
                StageTrace(
                    stage="error",
                    ok=False,
                    detail={"error_class": type(exc).__name__, "detail": str(exc)},
                )
            )
        return self._finish(result, question, user, surface, started)

    # -- stage wrapper -------------------------------------------------------

    @staticmethod
    def _stage(result: AskResult, name: str, fn: Any, *args: Any) -> Any:
        stage_started = time.monotonic()
        trace = StageTrace(stage=name)
        try:
            value = fn(*args)
            return value
        except Exception:
            trace.ok = False
            raise
        finally:
            trace.duration_ms = int((time.monotonic() - stage_started) * 1000)
            result.traces.append(trace)

    # -- stage 1: scope --------------------------------------------------------

    @staticmethod
    def _resolve_scope(
        user: Any, scope: str | None, agent_profile: str | None = None
    ) -> ResolvedScope:
        return resolve_scope_for_user(user, override=scope, agent_profile=agent_profile)

    # -- cache -------------------------------------------------------------

    def _check_cache(self, result: AskResult, resolved: ResolvedScope, question: str) -> Any | None:
        key = guardrails.cache_key(resolved.name, question, compute_schema_hash())
        cached = guardrails.cache_get(key)
        if cached is None:
            return None
        answer = cached.get("answer")
        if not (isinstance(answer, str) and answer.strip()):
            return None
        result.answer = answer
        result.output_type = cached.get("output_type", "")
        result.payload = cached.get("payload")
        if cached.get("intent"):
            result.intent = cached["intent"]
        if cached.get("citations"):
            result.citations = list(cached["citations"])
        result.cached = True
        result.traces.append(StageTrace(stage="cache", detail={"hit": True}))
        return cached

    @staticmethod
    def _search_knowledge(question: str, scope: str, intent: str) -> list[Any]:
        from ..context.providers import search_knowledge

        return search_knowledge(question, scope=scope, intent=intent)

    @staticmethod
    def _attach_kb(result: AskResult, snippets: list[Any]) -> None:
        """Cross-check: append cited Sources for knowledge/decision answers."""
        if not snippets or not result.answer:
            return
        from ..context.providers import merge_answer_with_kb, snippets_to_citations

        if not result.citations:
            result.citations = snippets_to_citations(snippets)
        if "Sources:" not in (result.answer or ""):
            result.answer = merge_answer_with_kb(result.answer or "", snippets)

    # -- library match (certified / metrics) --------------------------------

    @staticmethod
    def _match_library(question: str, resolved: ResolvedScope, model: type | None) -> Any:
        from .definitions import is_definition_question
        from .library import match_certified, match_metric

        hit = match_certified(question, scope=resolved.name, model=model)
        if hit is not None:
            return hit
        # "what is revenue?" → glossary/docs, not the revenue metric number.
        # Still allow "what is the number of …" (explicit count phrasing).
        from .intent import _DATA_FUZZY_RE, _DATA_RE

        if is_definition_question(question) and not (
            _DATA_RE.search(question or "") or _DATA_FUZZY_RE.search(question or "")
        ):
            return None
        return match_metric(question, model=model)

    @staticmethod
    def _model_named_in_question(question: str, resolved: ResolvedScope) -> type | None:
        """Best-effort: pick a visible model whose name appears in the question."""
        from ..introspect.router import tokenize

        q_tokens = set(tokenize(question or ""))
        if not q_tokens:
            return None
        best: tuple[int, type] | None = None
        for info in resolved.visible_index():
            candidates = {
                info.model_name.lower(),
                (info.verbose_name or "").lower().replace(" ", ""),
                info.label.split(".")[-1].lower(),
            }
            # also plural-ish: order/orders
            expanded = set(candidates)
            for c in list(candidates):
                if c:
                    expanded.add(c + "s")
                    if c.endswith("s") and len(c) > 3:
                        expanded.add(c[:-1])
            overlap = len(q_tokens & {t for t in expanded if t})
            if overlap and (best is None or overlap > best[0]):
                from django.apps import apps as django_apps

                try:
                    cls = django_apps.get_model(info.app_label, info.model_name)
                except LookupError:
                    continue
                best = (overlap, cls)
        return best[1] if best else None

    def _replay_library(
        self,
        result: AskResult,
        library_hit: Any,
        question: str,
        resolved: ResolvedScope,
        model: type | None,
        user: Any,
        return_qs: bool,
        confirm: bool,
    ) -> None:
        context = BuiltContext(
            text="",
            matched_models=list(resolved.visible_index()),
            report=ContextReport(),
        )
        if model is not None:
            label = f"{model._meta.app_label}.{model.__name__}"
            if any(m.label == label for m in context.matched_models):
                context.matched_models.sort(key=lambda m: m.label != label)
        allowed_models, allowed_paths, _join = self._stage(
            result, "pathfind", self._pathfind, resolved, context, model
        )
        output = TypedOutput(
            type="queryset_expr",
            value=library_hit.expression,
            explanation=library_hit.description or f"Replayed from {library_hit.source} library.",
        )
        result.output_type = output.type
        result.explanation = output.explanation
        result.certified = library_hit.source == "certified"
        result.library_source = library_hit.source
        self._stage(
            result,
            "execute",
            self._execute,
            output,
            resolved,
            allowed_models,
            allowed_paths,
            user,
            result,
            return_qs,
            question,
            model,
            confirm,
        )

    def _decision_metric_answers(
        self,
        question: str,
        resolved: ResolvedScope,
        model: type | None,
        user: Any,
        confirm: bool,
    ) -> dict[str, Any]:
        """Run overlapping governed metrics for a decision ask (zero LLM)."""
        from ..context.business import get_metrics, metrics_for_model
        from .formatter import fallback_answer
        from .library import LibraryHit

        if model is not None:
            label = f"{model._meta.app_label}.{model.__name__}"
            metrics = metrics_for_model(label, model.__name__)
        else:
            metrics = get_metrics()
        q_lower = " ".join((question or "").lower().split())
        q_tokens = set(q_lower.split())
        hits: list[LibraryHit] = []
        for name, meta in metrics.items():
            aliases = list(meta.get("aliases") or []) + [name.replace("_", " ")]
            matched = False
            for alias in aliases:
                alias_str = " ".join(str(alias).strip().lower().split())
                if len(alias_str) < 3:
                    continue
                if alias_str in q_lower or any(
                    t in q_tokens for t in alias_str.split() if len(t) >= 4
                ):
                    matched = True
                    break
            if not matched:
                continue
            expression = str(meta.get("expression") or "").strip()
            if not expression:
                continue
            hits.append(
                LibraryHit(
                    expression=expression,
                    source="metric",
                    name=name,
                    description=str(meta.get("description") or name),
                )
            )
            if len(hits) >= 3:
                break
        if not hits:
            return {}
        lines: list[str] = []
        payloads: list[Any] = []
        for hit in hits:
            scratch = AskResult()
            try:
                self._replay_library(scratch, hit, question, resolved, model, user, False, confirm)
            except AskError:
                continue
            if scratch.needs_confirmation:
                return {
                    "needs_confirmation": True,
                    "answer": scratch.answer,
                }
            if scratch.blocked or scratch.payload is None:
                continue
            value = fallback_answer(scratch.payload)
            lines.append(f"- {hit.description or hit.name}: {value}")
            payloads.append(scratch.payload)
        return {"lines": lines, "payloads": payloads} if lines else {}

    @staticmethod
    def _attach_follow_ups(result: AskResult, question: str, model: type | None) -> None:
        if result.blocked or result.payload is None or model is None:
            return
        from .drilldowns import suggest_drilldowns

        result.follow_ups = suggest_drilldowns(model, question, result.payload)

    @staticmethod
    def _match_definition(question: str, model: type | None) -> str | None:
        from .definitions import answer_definition, is_definition_question

        if not is_definition_question(question):
            return None
        return answer_definition(question, model=model)

    def _match_period(self, question: str, resolved: ResolvedScope, model: type | None) -> Any:
        """Zero-token year + per quarter/month group-bys — skips slow LLM format."""
        from .library import LibraryHit
        from .temporal import (
            is_period_breakdown_question,
            period_breakdown_expression,
            period_grain,
            year_in_question,
        )

        if not is_period_breakdown_question(question):
            return None
        target = model or self._model_named_in_question(question, resolved)
        if target is None:
            return None
        expr = period_breakdown_expression(target, question)
        if not expr:
            return None
        grain = period_grain(question) or "period"
        year = year_in_question(question)
        desc = f"{year} by {grain}" if year else f"By {grain}"
        return LibraryHit(
            expression=expr,
            source="period",
            name=f"per_{grain}",
            description=desc,
        )

    def _match_breakdown(self, question: str, resolved: ResolvedScope, model: type | None) -> Any:
        from .definitions import breakdown_expression, is_breakdown_question
        from .library import LibraryHit

        if not is_breakdown_question(question):
            return None
        target = model or self._model_named_in_question(question, resolved)
        if target is None:
            return None
        expr = breakdown_expression(question, target)
        if not expr:
            return None
        return LibraryHit(
            expression=expr,
            source="breakdown",
            name="per_choices",
            description="Breakdown by choice field",
        )

    def _match_temporal(self, question: str, resolved: ResolvedScope, model: type | None) -> Any:
        """Zero-token today/yesterday counts from schema date fields."""
        from .library import LibraryHit
        from .temporal import is_temporal_count_question, temporal_count_expression

        if not is_temporal_count_question(question):
            return None
        target = model or self._model_named_in_question(question, resolved)
        if target is None:
            return None
        expr = temporal_count_expression(target, question)
        if not expr:
            return None
        return LibraryHit(
            expression=expr,
            source="temporal",
            name="day_count",
            description="Count for the requested calendar day",
        )

    # -- stage 2: context ---------------------------------------------------

    @staticmethod
    def _build_context(
        question: str,
        resolved: ResolvedScope,
        model: type | None,
        instance: Any,
        session: Any = None,
        intent: str = "",
        user: Any = None,
    ) -> BuiltContext:
        # Docs belong to the KB path (knowledge/decision providers), not data/ORM.
        include_docs = intent in {"knowledge", "decision"}
        context = build_context(question, resolved, include_docs=include_docs)
        if model is not None:
            # pin the calling model to the front of the match list
            label = f"{model._meta.app_label}.{model.__name__}"
            pinned = [m for m in context.matched_models if m.label == label]
            if not pinned:
                for info in resolved.visible_index():
                    if info.label == label:
                        context.matched_models.insert(0, info)
                        context.text = render_tier1(info) + "\n\n" + context.text
                        break
            else:
                context.matched_models.sort(key=lambda m: m.label != label)
            context.text = (
                f"The user is currently viewing the {label} model "
                f"({model.__name__}). Answer about {model.__name__} unless the "
                "question clearly names a different model.\n\n" + context.text
            )
        if instance is not None:
            context.text += _render_instance_context(instance, resolved, user)
        if not context.matched_models:
            # follow-up questions ("and again?") may not name any model; with
            # conversation history the translate stage has enough to go on
            if session is not None and getattr(session, "history", None):
                return context
            # project-structure questions (migrations, urls, commands, admin)
            # need no model match: the registry sections are the context
            if any(name.startswith("registry:") for name, _t in context.report.sections):
                return context
            # lexical routing found nothing — still proceed if the tier0
            # catalog is in context so the LLM can pick models by meaning
            # (any language; class names need not appear in the question)
            if any(name == "tier0-index" for name, _t in context.report.sections):
                return context
            visible = [i.label for i in resolved.visible_index()]
            raise AskRoutingError(visible_models=visible)
        return context

    # -- stage 3: pathfinding ---------------------------------------------------

    @staticmethod
    def _pathfind(
        resolved: ResolvedScope,
        context: BuiltContext,
        model: type | None,
    ) -> tuple[dict[str, type], set[str], str]:
        from django.apps import apps as django_apps

        visible_labels = {i.label for i in resolved.visible_index()}
        label_to_model: dict[str, type] = {}
        sources = context.matched_models or list(resolved.visible_index())
        # when lexical routing missed (e.g. question language ≠ model names),
        # allow every visible model; the LLM picks from the tier0 catalog
        for info in sources:
            label_to_model[info.label] = django_apps.get_model(info.app_label, info.model_name)

        allowed_models = {m.__name__: m for m in label_to_model.values()}
        allowed_paths: set[str] = set()
        join_lines: list[str] = []

        # join pathfinding only among lexically matched models (cheap + precise).
        # fallback-to-all-visible skips cross-model joins; own fields still work.
        matched_labels = {m.label for m in context.matched_models}
        for label, model_cls in label_to_model.items():
            if matched_labels:
                joins = find_join_paths(
                    label, matched_labels - {label}, visible_labels=visible_labels
                )
            else:
                joins = {}
            allowed_paths |= expand_allowed_paths(
                model_cls,
                joins,
                label_to_model=label_to_model,
                visible_labels=visible_labels,
            )
            for target, path in joins.items():
                join_lines.append(f"from {label} reach {target} via '{path}'")

        # remove scope-level excluded paths and their descendants
        excluded_names = resolved.excluded_field_names()
        if excluded_names:
            allowed_paths = {
                p for p in allowed_paths if not any(seg in excluded_names for seg in p.split("__"))
            }

        join_note = (
            "Allowed relation paths:\n" + "\n".join(sorted(join_lines))
            if join_lines
            else "This question should be answerable from a single model."
        )
        policy_note = resolved.field_policy_note()
        if policy_note:
            join_note = f"{join_note}\n{policy_note}"
        return allowed_models, allowed_paths, join_note

    # -- stage 4: translate --------------------------------------------------

    def _translate(
        self,
        question: str,
        resolved: ResolvedScope,
        context: BuiltContext,
        join_note: str,
        session: Any,
    ) -> TypedOutput:
        history_note = ""
        if session is not None and getattr(session, "history", None):
            turns = "\n".join(f"Q: {t['q']}\nA: {t['a']}" for t in session.history[-3:])
            history_note = f"Recent conversation:\n{turns}\n"

        user_prompt = self.prompts["translate_user"].format(
            context=context.text,
            data_mode=resolved.data_mode,
            code_answers=resolved.code_answers,
            join_note=join_note,
            question=question,
            history_note=history_note,
        )
        response, _alias = complete_for_task(
            "translate",
            system=self.prompts["translate_system"],
            user=user_prompt,
            json_schema=OUTPUT_JSON_SCHEMA,
            max_tokens=1024,
        )
        self._provider_tokens = (response.tokens_in, response.tokens_out)
        try:
            return parse_typed_output(response.text)
        except AskOutputError:
            repair, _alias = complete_for_task(
                "translate",
                system=self.prompts["translate_system"],
                user=user_prompt + self.prompts["repair_suffix"],
                json_schema=OUTPUT_JSON_SCHEMA,
                max_tokens=1024,
            )
            self._provider_tokens = (
                self._provider_tokens[0] + repair.tokens_in,
                self._provider_tokens[1] + repair.tokens_out,
            )
            return parse_typed_output(repair.text)

    def _repair_translate(
        self,
        question: str,
        resolved: ResolvedScope,
        context: BuiltContext,
        join_note: str,
        failed: TypedOutput,
        error: AskValidationError,
    ) -> TypedOutput:
        """Single retry: feed the validation error back to the model."""
        user_prompt = self.prompts["translate_user"].format(
            context=context.text,
            data_mode=resolved.data_mode,
            code_answers=resolved.code_answers,
            join_note=join_note,
            question=question,
            history_note=(
                f"Your previous attempt failed validation.\n"
                f"Attempt: {failed.value}\n"
                f"Error: {error}\n"
                "Produce a corrected JSON output that satisfies the rules.\n"
            ),
        )
        response, _alias = complete_for_task(
            "translate",
            system=self.prompts["translate_system"],
            user=user_prompt,
            json_schema=OUTPUT_JSON_SCHEMA,
            max_tokens=1024,
        )
        tokens = getattr(self, "_provider_tokens", (0, 0))
        self._provider_tokens = (
            tokens[0] + response.tokens_in,
            tokens[1] + response.tokens_out,
        )
        return parse_typed_output(response.text)

    @staticmethod
    def _ground_to_metadata(
        output: TypedOutput,
        model: type | None,
        context: BuiltContext,
        question: str = "",
        surface: str = "",
        instance: Any = None,
    ) -> TypedOutput:
        """Prefer live ``_meta`` over invented prose / row scans for structure Qs.

        Grounds answers in host metadata (fields, choices, help_text) whenever
        the question clearly targets that metadata — without trusting the LLM
        to pick schema_lookup on its own.
        """
        from .outputs import TypedOutput as TO

        if output.type == "schema_lookup":
            return output

        anchor = None
        anchor_model = model
        if model is not None:
            anchor = f"{model._meta.app_label}.{model.__name__}"
        elif context.matched_models:
            info = context.matched_models[0]
            anchor = info.label
            from django.apps import apps as django_apps

            anchor_model = django_apps.get_model(info.app_label, info.model_name)

        if not anchor or anchor_model is None:
            return output

        targets_choices = _question_targets_choices_metadata(question, anchor_model)

        # "what statuses/choices" mis-translated as row scans / bare counts /
        # filter(status__in=[every choice]) — answer from _meta.choices instead
        # (only pure listings; counts, aggregates and groupings still execute)
        if output.type == "queryset_expr" and (
            _is_choices_enumeration_query(output.value, anchor_model)
            or (targets_choices and _is_bare_count(output.value))
        ):
            return TO(
                type="schema_lookup",
                value=anchor,
                explanation=output.explanation or "field options come from choices metadata",
            )

        # Status/choice questions answered as prose → re-ground to _meta
        if output.type == "prose_answer" and targets_choices:
            return TO(
                type="schema_lookup",
                value=anchor,
                explanation=output.explanation or "answer from model metadata",
            )

        # Only force schema dumps for explicit structure questions on admin.
        # Blanket "any prose on changelist" made "what is a promissory note?"
        # dump 49 Company fields — useless and looks hard-coded.
        from .definitions import structure_question

        if (
            output.type == "prose_answer"
            and surface == "admin"
            and model is not None
            and instance is None
            and structure_question(question)
        ):
            return TO(
                type="schema_lookup",
                value=anchor,
                explanation=output.explanation or "answer from model metadata",
            )
        return output

    # -- stage 5: validation & execution ------------------------------------

    def _execute(
        self,
        output: TypedOutput,
        resolved: ResolvedScope,
        allowed_models: dict[str, type],
        allowed_paths: set[str],
        user: Any,
        result: AskResult,
        return_qs: bool,
        question: str,
        model: type | None = None,
        confirm: bool = False,
    ) -> None:
        result.tokens_in, result.tokens_out = getattr(self, "_provider_tokens", (0, 0))

        if output.type == "refuse":
            result.answer = self._localize_prose(question, output.value)
            return
        if output.type == "prose_answer":
            text = self._localize_prose(question, output.value)
            result.payload = text
            result.answer = text
            return
        if output.type == "code_snippet":
            if not resolved.code_answers:
                raise AskValidationError(
                    "Code answers are not enabled for your scope.",
                    matched_pattern="code_answers",
                )
            try:
                ast.parse(output.value)
            except SyntaxError as exc:
                raise AskValidationError(
                    "Generated code failed the syntax check.", matched_pattern="syntax"
                ) from exc
            result.payload = {"code": output.value, "display_only": True}
            result.answer = output.value
            return
        if output.type == "schema_lookup":
            # Admin/mixin anchors win: "ask about this model" means THIS model
            label = output.value
            if model is not None:
                label = f"{model._meta.app_label}.{model.__name__}"
            result.payload = self._schema_lookup(label, resolved)
            return
        if output.type == "url_lookup":
            result.payload = self._url_lookup(output.value)
            return
        if output.type == "migration_check":
            from ..introspect.registry import migration_status

            result.payload = migration_status()
            return

        # queryset_expr
        from ..introspect.schema import get_excluded_fields
        from .executor import run_queryset_expression

        validator = QuerysetValidator(
            allowed_models,
            allowed_paths,
            condition_only=resolved.condition_only_field_names(),
            aggregate_only=resolved.aggregate_only_field_names(),
        )
        assumptions: list[str] = []
        expr_value = self._anchor_dangling_chain(output.value, model, allowed_models)
        if expr_value != output.value and model is not None:
            assumptions.append(
                f"Started the query from {model.__name__} (the model you asked from)."
            )
        result.generated_expression = expr_value
        try:
            self._check_temporal_intent(question, expr_value)
        except AskValidationError as exc:
            if getattr(exc, "matched_pattern", None) != "temporal-intent":
                raise
            from .temporal import inject_temporal_filter

            target = model
            if target is None and allowed_models:
                # pick the model named in the expression if present
                for name, cls in allowed_models.items():
                    if name in expr_value:
                        target = cls
                        break
            fixed = inject_temporal_filter(expr_value, target, question)
            if not fixed:
                raise AskValidationError(
                    "I understood you mean today/yesterday, but I could not find "
                    "a date field to filter on for that question.",
                    matched_pattern="temporal-intent",
                ) from exc
            expr_value = fixed
            result.generated_expression = expr_value
            assumptions.append("Added a date filter for the time words in the question.")

        excluded = resolved.output_hidden_field_names()
        for model_cls in allowed_models.values():
            excluded |= get_excluded_fields(model_cls)

        execution, queryset, validated = run_queryset_expression(
            expr_value,
            validator,
            user=user,
            scope=resolved,
            excluded_fields=excluded,
            return_qs=return_qs,
            confirm=confirm,
        )
        result.generated_expression = validated
        if return_qs and queryset is not None:
            result.queryset = queryset
            result.receipt = self._receipt(validated, resolved, result, None, assumptions)
            return

        result.payload = execution.payload
        result.cost_estimate = execution.estimated_cost or 0.0
        result.aggregate_groups = execution.aggregate_groups

        kind = execution.kind if execution is not None else ""
        row_count = execution.row_count if execution is not None else None
        if kind == "collapsed_count":
            assumptions.append(
                f"More than {ask_settings.MAX_ROWS} rows matched; the answer shows the count only."
            )
        if resolved.data_mode == "aggregates_only" and execution.kind == "rows":
            count = execution.row_count or 0
            result.payload = {"row_count": count, "note": "aggregates-only scope"}
            assumptions.append("Your scope returns counts only; the rows were reduced to a count.")
        result.receipt = self._receipt(validated, resolved, result, row_count, assumptions)

    @staticmethod
    def _receipt(
        expression: str,
        resolved: ResolvedScope,
        result: AskResult,
        row_count: int | None,
        assumptions: list[str],
    ) -> AnswerReceipt | None:
        """Describe the validated query; a receipt failure never fails the answer."""
        try:
            return build_receipt(
                expression,
                scope=resolved.name,
                row_filter=resolved.row_filter is not None,
                row_count=row_count,
                source=result.library_source or "generated",
                assumptions=assumptions,
            )
        except Exception:  # pragma: no cover - defensive: receipts are advisory
            return None

    # day-level time words across scripts; a wrong-window count is a silent
    # lie, so a temporal question must produce a temporally filtered query
    _TEMPORAL_WORDS = frozenset(
        {
            "today",
            "yesterday",
            "اليوم",
            "أمس",
            "امس",
            "البارحة",
            "hoy",
            "ayer",
            "aujourd",
            "hier",
            "heute",
            "gestern",
        }
    )
    _TEMPORAL_EXPR_MARKERS = (
        "timezone.",
        "timedelta",
        "date.today",
        "datetime.now",
        "datetime(",
        "date(",
        "Now()",
        "__date",
        "__year",
        "__month",
        "__day",
        "__week",
        "__hour",
        "__gte",
        "__lte",
        "__gt",
        "__lt",
        "__range",
    )

    @classmethod
    def _check_temporal_intent(cls, question: str, expr: str) -> None:
        """Reject a query that ignored the question's time window.

        "how many created today?" answered with an unfiltered count is a
        plausible-looking wrong number — the most expensive failure mode.
        Raising here routes into the one-shot self-repair with a precise error.
        """
        from ..introspect.router import _within_one_edit

        q_words = re.findall(r"[\w]+", question.lower(), re.UNICODE)
        asked_temporal = any(
            w in cls._TEMPORAL_WORDS
            or (len(w) >= 4 and any(_within_one_edit(w, t) for t in ("today", "yesterday")))
            for w in q_words
        )
        if not asked_temporal:
            return
        if any(marker in expr for marker in cls._TEMPORAL_EXPR_MARKERS):
            return
        raise AskValidationError(
            "The question asks about a specific day (today/yesterday) but the "
            "expression has no date filter. Filter on a date/datetime field, "
            "e.g. .filter(<field>__date=timezone.localdate()).",
            matched_pattern="temporal-intent",
        )

    @staticmethod
    def _anchor_dangling_chain(expr: str, model: Any, allowed_models: dict[str, type]) -> str:
        """Root a chain the LLM left dangling (".filter(...)") at the anchor model.

        Only fires when the surface anchored a model (admin/mixin) and that
        model is in scope; the validator still gates the final expression.
        """
        expr = expr.strip()
        if not expr.startswith((".", "objects.")):
            return expr
        if model is None or model.__name__ not in allowed_models:
            return expr
        if expr.startswith("objects."):
            return f"{model.__name__}.{expr}"
        if expr.startswith(".objects"):
            return f"{model.__name__}{expr}"
        return f"{model.__name__}.objects{expr}"

    @staticmethod
    def _localize_prose(question: str, text: str) -> str:
        """Keep prose/refuse answers in the question's language/script."""
        from .formatter import _leaks_orm, _looks_garbled, rewrite_in_question_language
        from .language import ensure_answer_language, same_script

        safe = None
        if text and (_leaks_orm(text) or _looks_garbled(text)):
            # Never ship ORM snippets or broken free-model soup to end users.
            text = (
                "I can only answer read-only questions about data you're "
                "allowed to see — without changing anything."
            )
        if text and not same_script(question, text):
            safe = (
                f"I didn't understand “{(question or '').strip()}”. "
                "Please ask a clearer question about the data in this project."
            )
        return ensure_answer_language(
            question,
            text,
            rewrite=rewrite_in_question_language,
            fallback=safe,
        )

    # -- stage 6: format --------------------------------------------------------

    @staticmethod
    def _format_library(question: str, result: AskResult) -> None:
        """Human answers for library hits — zero-token, no raw JSON."""
        from .charts import chart_from_payload
        from .formatter import humanize_library_answer

        if result.chart is None and result.payload is not None:
            result.chart = chart_from_payload(result.payload)
        if result.answer is not None:
            return
        if result.library_source == "breakdown" and isinstance(result.payload, list):
            labeled = _label_breakdown_rows(question, result.payload)
            if labeled:
                result.answer = labeled
                return
        if result.library_source == "period" and isinstance(result.payload, list):
            from .temporal import humanize_period_rows, period_grain, year_in_question

            result.answer = humanize_period_rows(
                result.payload,
                grain=period_grain(question) or "quarter",
                year=year_in_question(question),
            )
            return
        result.answer = humanize_library_answer(
            question,
            result.payload,
            description=result.explanation or "",
            source=result.library_source,
        )

    def _format(self, question: str, result: AskResult, resolved: ResolvedScope) -> None:
        from .charts import chart_from_payload

        if result.chart is None and result.payload is not None:
            result.chart = chart_from_payload(result.payload)

        if result.answer is not None:
            return  # prose/refuse/code already answered

        # Schema / URL / migration answers are facts from the host project —
        # render deterministically, then only translate into the question language.
        from .metadata import is_metadata_payload, render_metadata_answer

        if is_metadata_payload(result.output_type, result.payload):
            from .formatter import rewrite_in_question_language
            from .language import dominant_script

            facts = render_metadata_answer(result.output_type, result.payload, question=question)
            # Always translate structured metadata when the question isn't Latin —
            # field names stay as-is; headings/about get localized.
            if dominant_script(question) not in (None, "latin"):
                result.answer = rewrite_in_question_language(question, facts) or facts
            else:
                result.answer = facts
            return

        try:
            answer, tokens_in, tokens_out = _format_with_llm(
                question, result.payload, result.explanation
            )
            result.tokens_in += tokens_in
            result.tokens_out += tokens_out
            result.answer = answer
        except AskError:
            from .formatter import humanize_data_answer

            result.answer = humanize_data_answer(question, result.payload)

        self._cache_aggregate(result, resolved, question)

    @staticmethod
    def _cache_aggregate(result: AskResult, resolved: Any, question: str) -> None:
        """Cache aggregate-style answers (never blank — UI would show "No answer.")."""
        if (
            result.payload is None
            or result.blocked
            or result.cached
            # a guarded policy aggregate must be checked per user, never replayed
            or result.aggregate_groups
            or not isinstance(result.answer, str)
            or not result.answer.strip()
        ):
            return
        key = guardrails.cache_key(resolved.name, question, compute_schema_hash())
        guardrails.cache_set(
            key,
            {
                "answer": result.answer,
                "output_type": result.output_type,
                "payload": result.payload,
                "intent": result.intent,
                "citations": result.citations,
            },
            compute_schema_hash(),
        )

    # -- lookups -----------------------------------------------------------

    @staticmethod
    def _schema_lookup(label: str, resolved: ResolvedScope) -> dict[str, Any]:
        for info in resolved.visible_index():
            if info.label.lower() == label.lower() or info.model_name.lower() == label.lower():
                return {
                    "model": info.label,
                    "verbose_name": info.verbose_name,
                    # only host-provided text — never invent business meaning
                    "about": info.docstring or info.business_note,
                    "fields": [
                        {
                            "name": f.name,
                            "verbose_name": f.verbose_name,
                            "type": f.internal_type,
                            "help": f.help_text,
                            "related_model": f.related_model,
                            "choices": [
                                {"value": str(value), "label": str(display)}
                                for value, display in (f.choices or ())
                            ],
                        }
                        for f in info.fields
                    ],
                }
        visible = [i.label for i in resolved.visible_index()]
        raise AskRoutingError(
            f"Model {label!r} is not visible to your scope.", visible_models=visible
        )

    @staticmethod
    def _url_lookup(keyword: str) -> list[dict[str, str]]:
        from ..introspect.registry import list_urls

        keyword_lower = keyword.lower()
        return [
            u
            for u in list_urls()
            if keyword_lower in u["pattern"].lower()
            or keyword_lower in u["name"].lower()
            or keyword_lower in u["view"].lower()
        ][:30]

    # -- finish & audit ----------------------------------------------------

    def _finish(
        self,
        result: AskResult,
        question: str,
        user: Any,
        surface: str,
        started: float,
    ) -> AskResult:
        result.duration_ms = int((time.monotonic() - started) * 1000)
        if ask_settings.AUDIT:
            result.audit_id = _write_audit(
                result, question, user, surface, getattr(self, "_audit_context", None)
            )
            if result.audit_id is None and ask_settings.AUDIT_REQUIRED:
                _withhold_unaudited(result)
        return result


def _label_breakdown_rows(question: str, rows: list) -> str | None:
    """Map choice codes to labels when the breakdown field has choices."""
    if not rows or not isinstance(rows[0], dict):
        return None
    keys = [k for k in rows[0] if k != "n"]
    if len(keys) != 1:
        return None
    field_name = keys[0]
    from django.apps import apps as django_apps

    for model in django_apps.get_models():
        try:
            field = model._meta.get_field(field_name)
        except Exception:  # noqa: BLE001
            continue
        choices = getattr(field, "choices", None) or ()
        if not choices:
            continue
        label_map = {str(v): str(lbl) for v, lbl in choices}
        label_map["None"] = "unset"
        label_map[""] = "unset"
        lines = []
        for row in rows[:40]:
            raw = row.get(field_name)
            key = str(raw) if raw is not None else "None"
            human = label_map.get(key, key)
            lines.append(f"{human}: {row.get('n', 0)}")
        return "\n".join(lines) if lines else None
    return None


def _render_instance_context(instance: Any, resolved: ResolvedScope, user: Any = None) -> str:
    """The single row-value exception: one PII-stripped record for ask_about.

    Relations to models the scope cannot see are left out, and a record is
    not rendered at all when its model is hidden from the scope or the row
    lies outside the scope's row filter / object permissions (see
    record_visibility).
    """
    from .record_visibility import hidden_record_fields, record_in_scope, record_model_visible

    if not record_model_visible(instance, resolved):
        return ""
    if not record_in_scope(instance, resolved, user):
        return ""
    excluded = hidden_record_fields(instance, resolved)
    values = []
    for f in instance._meta.concrete_fields:
        if f.name in excluded:
            continue
        values.append(f"  {f.name} = {getattr(instance, f.name, None)!r}")
    label = instance._meta.label
    return f"\n\nThe record in question ({label} pk={instance.pk}):\n" + "\n".join(values)


def _is_choices_enumeration_query(expr: str, model: type) -> bool:
    """True when the expression only lists a choices field's options.

    Models sometimes answer \"what statuses exist?\" with ``.values("status")``
    or ``.filter(status__in=[<every choice>])`` instead of reading ``choices``.
    Only those shapes count: the chain may use ``filter``/``values``/
    ``values_list``/``distinct``/``order_by``/``all`` and nothing else, a
    projection must be exactly one choices field, and an ``__in`` filter must
    be the filter's only condition and list every choice as literals.
    Anything that counts, aggregates, groups, adds conditions or projects
    other columns is a data query and is executed. Unparseable input is not
    an enumeration (the validator reports it).
    """
    import ast

    text = (expr or "").strip()
    if not text:
        return False
    choices = _choices_values_by_field(model)
    if not choices:
        return False
    try:
        node = ast.parse(text, mode="eval").body
    except SyntaxError:
        return False

    calls: list[ast.Call] = []
    while isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        calls.append(node)
        node = node.func.value
    if not calls:
        return False

    listing = {"filter", "values", "values_list", "distinct", "order_by", "all"}
    if any(call.func.attr not in listing for call in calls):
        return False

    projects_choice = False
    filters_every_choice = False
    for call in calls:
        name = call.func.attr
        if name in ("values", "values_list"):
            args = call.args
            if (
                call.keywords
                or len(args) != 1
                or not isinstance(args[0], ast.Constant)
                or args[0].value not in choices
            ):
                return False
            projects_choice = True
        elif name == "filter":
            if call.args or len(call.keywords) != 1:
                return False
            kw = call.keywords[0]
            field = (kw.arg or "")[: -len("__in")] if (kw.arg or "").endswith("__in") else ""
            if field not in choices:
                return False
            try:
                listed = ast.literal_eval(kw.value)
            except (ValueError, SyntaxError):
                return False
            if not isinstance(listed, (list, tuple, set)):
                return False
            if not {str(v) for v in choices[field]} <= {str(v) for v in listed}:
                return False
            filters_every_choice = True
    return projects_choice or filters_every_choice


def _choices_values_by_field(model: type) -> dict[str, list[Any]]:
    from ..introspect.schema import build_model_info

    return {
        f.name: [value for value, _label in f.choices]
        for f in build_model_info(model).fields
        if f.choices
    }


def _is_bare_count(expr: str) -> bool:
    """``Model.objects.count()`` with no filter — often a mis-translation of metadata Qs."""
    import re

    text = " ".join((expr or "").split())
    return bool(re.fullmatch(r"\w+\.objects\.count\(\)", text))


def _light_stem(token: str) -> str:
    """Tiny multilingual stem so حالة≈حالات and status≈statuses."""
    import re

    t = token
    if re.search(r"[\u0600-\u06FF]", t):
        for suffix in ("ات", "ون", "ين", "ان", "ة", "ه"):
            if len(t) > len(suffix) + 2 and t.endswith(suffix):
                return t[: -len(suffix)]
        return t
    for suffix in ("ies", "es", "s"):
        if t.endswith(suffix) and len(t) - len(suffix) >= 3:
            return t[: -len(suffix)]
    return t


def _question_targets_choices_metadata(question: str, model: type) -> bool:
    """True when the question overlaps a choices-field name/verbose/label.

    Used to redirect \"what statuses exist?\" away from a mistaken ``.count()``.
    Does not fire on plain model-noun overlap (so \"how many X?\" stays a count).
    """
    from ..introspect.router import tokenize
    from ..introspect.schema import build_model_info

    q_stems = {_light_stem(t) for t in tokenize(question)}
    if not q_stems:
        return False
    info = build_model_info(model)
    for f in info.fields:
        if not f.choices:
            continue
        candidates = [f.name, f.verbose_name]
        for value, label in f.choices:
            candidates.append(str(value))
            candidates.append(str(label))
        for cand in candidates:
            for tok in tokenize(str(cand)):
                if _light_stem(tok) in q_stems:
                    return True
    return False


def _format_with_llm(question: str, payload: Any, explanation: str) -> tuple[str, int, int]:
    from .formatter import format_answer

    return format_answer(question, payload, explanation)


def _write_audit(
    result: AskResult, question: str, user: Any, surface: str, context: Any = None
) -> int | None:
    try:
        from ..models import AskLog

        store_prompts = bool(ask_settings.AUDIT_STORE_PROMPTS)
        error_trace = next((t for t in result.traces if t.stage == "error"), None)
        log = AskLog.objects.create(
            user=user if getattr(user, "pk", None) else None,
            scope=result.scope,
            surface=surface,
            question=question,
            question_hash=AskLog.hash_text(question),
            output_type=result.output_type,
            generated_expression=result.generated_expression,
            answer_preview=(result.answer or "")[:500],
            prompt_text=question if store_prompts else "",
            response_text=(result.answer or "") if store_prompts else "",
            tokens_in=result.tokens_in,
            tokens_out=result.tokens_out,
            cost_estimate=result.cost_estimate,
            duration_ms=result.duration_ms,
            blocked=result.blocked,
            blocked_stage=result.blocked_stage,
            error_class=error_trace.detail.get("error_class", "") if error_trace else "",
            error_detail=error_trace.detail.get("detail", "") if error_trace else "",
            client_id=getattr(context, "client_id", "") or "",
            token_subject=getattr(context, "token_subject", "") or "",
            token_issuer=getattr(context, "token_issuer", "") or "",
            receipt=_receipt_for_audit(result),
            aggregate_groups=None if result.blocked else result.aggregate_groups,
        )
        return log.pk
    except Exception:  # noqa: BLE001 - auditing must never break answering
        return None


def _probe_audit() -> None:
    """Raise AskAuditError when the AskLog table cannot be reached."""
    from ..exceptions import AskAuditError

    try:
        from ..models import AskLog

        AskLog.objects.exists()
    except Exception as exc:  # any failure means no audit trail
        raise AskAuditError(detail=type(exc).__name__) from exc


def _withhold_unaudited(result: AskResult) -> None:
    """Drop everything the caller could read from an answer with no audit row."""
    from ..exceptions import AskAuditError

    result.blocked = True
    result.blocked_stage = "audit"
    result.output_type = "refuse"
    result.answer = AskAuditError().user_message
    result.payload = None
    result.queryset = None
    result.chart = None
    result.receipt = None
    result.aggregate_groups = None
    result.citations = []
    result.follow_ups = []
    result.needs_confirmation = False


def _receipt_for_audit(result: AskResult) -> dict | None:
    """The receipt as stored on AskLog; None when blocked or not serialisable."""
    if result.receipt is None or result.blocked:
        return None
    try:
        return result.receipt.to_dict()
    except Exception:  # noqa: BLE001 - a bad receipt must not cost the audit row
        return None


def ask(question: str, **kwargs: Any) -> AskResult:
    """Module-level convenience mirror of Pipeline().run()."""
    return Pipeline().run(question, **kwargs)
