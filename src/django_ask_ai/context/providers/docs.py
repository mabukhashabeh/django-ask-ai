"""Local markdown / CONTEXT_DOCS provider."""

from __future__ import annotations

from ..business import route_doc_chunks
from .base import ContextSnippet


class LocalDocsProvider:
    name = "docs"

    def supports(self, intent: str) -> bool:
        return intent in {"knowledge", "decision"}

    def search(
        self,
        question: str,
        *,
        scope: str,
        intent: str,
        limit: int = 5,
    ) -> list[ContextSnippet]:
        chunks = route_doc_chunks(question, max_chunks=limit)
        out: list[ContextSnippet] = []
        for i, (heading, body) in enumerate(chunks):
            out.append(
                ContextSnippet(
                    title=heading or "docs",
                    excerpt=(body or "")[:800],
                    source=self.name,
                    score=float(limit - i),
                )
            )
        return out
