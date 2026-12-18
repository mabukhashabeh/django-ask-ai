"""Deterministic clarify replies for opaque / empty asks — no LLM.

Keeps the product feeling like an assistant when the user types noise
(``PAL``, ``???``) without trusting a free model to invent Spanish/French
refusals. Topics are derived from the host schema + ASK_CONTEXT metrics only.
"""

from __future__ import annotations

import re
from typing import Any

from .language import dominant_script

_OPAQUE_RE = re.compile(r"^[\W_]+$")


def is_opaque_question(question: str) -> bool:
    """True for acronyms / gibberish that should not burn a translate call."""
    q = (question or "").strip()
    if not q:
        return True
    if _OPAQUE_RE.match(q):
        return True
    tokens = q.split()
    if len(tokens) == 1:
        tok = tokens[0]
        # short ALLCAPS / mixed junk: PAL, XYZ, asdf
        if tok.isalpha() and len(tok) <= 4 and tok.upper() == tok:
            return True
        if tok.isalpha() and len(tok) <= 3:
            return True
    return False


def topic_labels(resolved: Any, *, limit: int = 8) -> list[str]:
    """Human labels from visible models + aliases of metrics the scope may see."""
    labels: list[str] = []
    try:
        for info in resolved.visible_index():
            if info.app_label in {"admin", "auth", "contenttypes", "sessions"}:
                continue
            noun = (info.verbose_name or info.model_name).lower()
            if noun and noun not in labels:
                labels.append(noun)
            if len(labels) >= limit:
                return labels
    except Exception:  # noqa: BLE001
        pass
    try:
        for name, meta in _safe_metrics(resolved).items():
            aliases = meta.get("aliases") or []
            label = (aliases[0] if aliases else name.replace("_", " ")).lower()
            if label and label not in labels:
                labels.append(label)
            if len(labels) >= limit:
                break
    except Exception:  # noqa: BLE001
        pass
    return labels[:limit]


def clarify_answer(question: str, resolved: Any) -> str:
    """Short clarify in the question's script family — never invents domain."""
    script = dominant_script(question) or "latin"
    # Arabic replies list model nouns only — English metric aliases look broken.
    topics = topic_labels(resolved, limit=6 if script != "arabic" else 8)
    if script == "arabic":
        model_only = [
            t
            for t in topics
            if t
            not in {
                a.lower()
                for _n, m in _safe_metrics(resolved).items()
                for a in (m.get("aliases") or [_n])
            }
        ]
        topic_bit = "، ".join(model_only[:6] or topics[:4]) or "البيانات المتاحة"
        return (
            f"لم أفهم السؤال «{question.strip()}». "
            f"جرّب السؤال عن: {topic_bit}، أو صِغ سؤالاً مثل "
            f"«كم عدد …؟» أو «ما معنى …؟»."
        )
    topic_bit = ", ".join(topics[:6]) if topics else "the models visible in your scope"
    # Default Latin-family template is English. Romance leakage from free
    # models is what this path exists to avoid.
    return (
        f"I didn't understand “{question.strip()}”. "
        f"Try asking about {topic_bit}, or a concrete question like "
        f"“how many …?” or “what is …?”."
    )


def _safe_metrics(resolved: Any = None) -> dict:
    """Governed metrics the resolved scope may see (none on error)."""
    try:
        from ..context.metric_visibility import visible_metrics

        return visible_metrics(resolved)
    except Exception:  # noqa: BLE001
        return {}
