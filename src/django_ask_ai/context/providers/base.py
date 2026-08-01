"""Pluggable business-knowledge context providers (docs, MCP/Jira, …)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ContextSnippet:
    """One cited fragment from a knowledge source."""

    title: str
    excerpt: str
    source: str  # provider name, e.g. "docs" | "mcp"
    url: str = ""
    score: float = 0.0

    def to_public(self) -> dict[str, str]:
        out = {"title": self.title, "source": self.source, "excerpt": self.excerpt[:400]}
        if self.url:
            out["url"] = self.url
        return out


class ContextProvider(Protocol):
    name: str

    def supports(self, intent: str) -> bool: ...

    def search(
        self,
        question: str,
        *,
        scope: str,
        intent: str,
        limit: int = 5,
    ) -> list[ContextSnippet]: ...


def snippets_to_citations(snippets: list[ContextSnippet]) -> list[dict[str, str]]:
    return [s.to_public() for s in snippets]


def render_snippets_block(snippets: list[ContextSnippet]) -> str:
    if not snippets:
        return ""
    lines = ["business knowledge (cite these; do not invent):"]
    for i, s in enumerate(snippets, 1):
        bit = f"[{i}] ({s.source}) {s.title}"
        if s.url:
            bit += f" <{s.url}>"
        bit += f"\n{s.excerpt.strip()}"
        lines.append(bit)
    return "\n".join(lines)


def merge_answer_with_kb(base: str, snippets: list[ContextSnippet]) -> str:
    """Append a Sources section so answers stay auditable."""
    text = (base or "").strip()
    if not snippets:
        return text
    cites = []
    for s in snippets:
        label = s.title or s.source
        if s.url:
            cites.append(f"- {label} ({s.source}): {s.url}")
        else:
            cites.append(f"- {label} ({s.source})")
            if s.excerpt:
                cites.append(f"  {s.excerpt[:200]}")
    block = "Sources:\n" + "\n".join(cites)
    if not text:
        # KB-only answer from excerpts
        body = "\n\n".join(f"{s.title}: {s.excerpt}".strip() for s in snippets if s.excerpt)
        return f"{body}\n\n{block}".strip()
    return f"{text}\n\n{block}"
