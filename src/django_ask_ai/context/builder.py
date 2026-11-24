"""Assemble per-question context within the token budget.

Deterministic priority when trimming: Tier1 models > glossary > registries >
doc chunks. Never hard-fails; drops lowest-priority sections and records the
drop in the ContextReport.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..conf import ask_settings
from ..introspect.router import route_question, tokenize
from ..introspect.schema import ModelInfo, render_tier1
from .business import get_glossary, get_rules, render_metrics_block, route_doc_chunks
from .metric_visibility import visible_metrics
from .scopes import ResolvedScope


def estimate_tokens(text: str) -> int:
    """Cheap heuristic: ~4 chars per token."""
    return max(1, len(text) // 4)


@dataclass
class ContextReport:
    sections: list[tuple[str, int]] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return sum(tokens for _name, tokens in self.sections)


@dataclass
class BuiltContext:
    text: str
    matched_models: list[ModelInfo]
    report: ContextReport


_REGISTRY_TRIGGERS = {
    "url": "urls",
    "endpoint": "urls",
    "route": "urls",
    "api": "urls",
    "migration": "migrations",
    "migrate": "migrations",
    "command": "commands",
    "admin": "admin",
}


def _registry_sections(question: str) -> list[tuple[str, str]]:
    """Registry facts included only when lexically relevant."""
    from ..introspect import registry

    q_tokens = set(tokenize(question))
    wanted = {kind for trigger, kind in _REGISTRY_TRIGGERS.items() if trigger in q_tokens}
    sections: list[tuple[str, str]] = []
    if "urls" in wanted:
        urls = registry.list_urls()[:60]
        lines = [f"{u['pattern']} name={u['name']} view={u['view']}" for u in urls]
        sections.append(("registry:urls", "project URLs:\n" + "\n".join(lines)))
    if "migrations" in wanted:
        status = registry.migration_status()
        sections.append(("registry:migrations", f"migration status: {status}"))
    if "commands" in wanted:
        commands = ", ".join(registry.list_management_commands())
        sections.append(("registry:commands", f"management commands: {commands}"))
    if "admin" in wanted:
        models = ", ".join(registry.list_admin_models())
        sections.append(("registry:admin", f"admin-registered models: {models}"))
    return sections


def build_context(
    question: str,
    scope: ResolvedScope,
    *,
    include_docs: bool = False,
) -> BuiltContext:
    """Assemble LLM context for one ask.

    ``include_docs`` is False for pure data/structure asks so CONTEXT_DOCS
    never leak into ORM translation (intent-gated providers own the KB path).
    Pass True for knowledge/decision when the pipeline still needs a translate
    step and has not already answered from the provider registry.
    """
    budget = int(ask_settings.CONTEXT_TOKEN_BUDGET)
    report = ContextReport()

    visible = scope.visible_index()
    glossary = get_glossary()
    matched = route_question(
        question,
        visible,
        max_models=int(ask_settings.TIER1_MAX_MODELS),
        glossary=glossary,
    )

    # priority-ordered candidate sections
    candidates: list[tuple[str, str, int]] = []  # (name, text, priority)

    for info in matched:
        candidates.append((f"tier1:{info.label}", render_tier1(info), 0))

    if glossary:
        text = "glossary:\n" + "\n".join(f"- {k}: {v}" for k, v in sorted(glossary.items()))
        candidates.append(("glossary", text, 1))
    rules = get_rules()
    if rules:
        candidates.append(("rules", "business rules:\n" + "\n".join(f"- {r}" for r in rules), 1))
    metrics_block = render_metrics_block(visible_metrics(scope))
    if metrics_block:
        candidates.append(("metrics", metrics_block, 1))

    for name, text in _registry_sections(question):
        candidates.append((name, text, 2))

    if include_docs:
        for heading, body in route_doc_chunks(question):
            candidates.append((f"doc:{heading}", f"[{heading}]\n{body}", 3))

    # tier0 one-liner index — primary catalog when lexical routing found
    # nothing (common for questions in a language that doesn't overlap model
    # class names); otherwise orientation for non-matched models
    matched_labels = {m.label for m in matched}
    others = [i.one_liner for i in visible if i.label not in matched_labels]
    if others:
        heading = (
            "visible models (pick the relevant ones):\n"
            if not matched
            else "other visible models:\n"
        )
        candidates.append(("tier0-index", heading + "\n".join(others), 2))

    # assemble within budget, dropping lowest priority first
    candidates.sort(key=lambda c: c[2])
    parts: list[str] = []
    used = 0
    for name, text, _priority in candidates:
        tokens = estimate_tokens(text)
        if used + tokens > budget:
            report.dropped.append(name)
            continue
        parts.append(text)
        used += tokens
        report.sections.append((name, tokens))

    return BuiltContext(text="\n\n".join(parts), matched_models=matched, report=report)
