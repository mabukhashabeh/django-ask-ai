"""Script/language helpers — keep answers in the user's language.

Generic (not locale- or product-specific): detect the dominant writing system
of the question and refuse to ship a prose answer in a different system.
Also catch common Latin-script language leaks (ES/FR/DE into English).
"""

from __future__ import annotations

import re
from typing import Callable

_SCRIPTS: list[tuple[str, re.Pattern[str]]] = [
    ("arabic", re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]")),
    ("cjk", re.compile(r"[\u3040-\u30FF\u3400-\u4DBF\u4E00-\u9FFF\uAC00-\uD7AF]")),
    ("cyrillic", re.compile(r"[\u0400-\u04FF]")),
    ("latin", re.compile(r"[A-Za-z\u00C0-\u024F]")),
]

# Scripts that must not appear in an answer when the question lacks them.
# Latin is excluded: Arabic/CJK questions often keep field names / Q3 / URLs.
_PROSE_SCRIPTS = frozenset({"arabic", "cjk", "cyrillic"})

# English questions must not get ES/FR/DE prose back (all share Latin letters).
_FOREIGN_LATIN_RE = re.compile(
    r"(?ix)"
    r"("
    r"\b(podr[ií]as|especificar|pregunta|m[eé]trica|temas|disponibles|"
    r"pedidos|ingresos|clientes|env[ií]os|cu[aá]l|necesitas|respuesta|"
    r"no\s+es\s+clara)\b"
    r"|¿|¡"
    r"|\b(pourriez|veuillez|sujets|commandes|revenus|n['’]est\s+pas\s+claire)\b"
    r"|«|»"
    r"|\b(im\s+glossar|nicht\s+erw[aä]hnt|bekannten\s+begriffe|begriffe|"
    r"glossardefinition|umsatz|verk[aä]ufe|lieferung|ohne\s+versand|"
    r"k[oö]nnten|unbekannt|bitte\s+geben)\b"
    r"|[äöüÄÖÜß]"
    r")"
)
_ENGLISH_HINT_RE = re.compile(
    r"(?i)\b(how|many|what|which|where|when|why|is|are|the|of|"
    r"total|count|show|list|please|status|define)\b"
)


def dominant_script(text: str) -> str | None:
    """Return the most frequent letter-script in ``text``, or None if none."""
    counts = {name: len(pattern.findall(text or "")) for name, pattern in _SCRIPTS}
    best = max(counts, key=counts.get)  # type: ignore[arg-type]
    return best if counts[best] > 0 else None


def scripts_present(text: str) -> set[str]:
    """Which letter-scripts appear at least once in ``text``."""
    return {name for name, pattern in _SCRIPTS if pattern.search(text or "")}


def latin_language_leak(question: str, answer: str) -> bool:
    """True when an English-looking question got non-English Latin prose back."""
    q, a = question or "", answer or ""
    if dominant_script(q) not in (None, "latin"):
        return False
    if dominant_script(a) != "latin":
        return False
    # Question already foreign-Latin → allow matching answer
    if _FOREIGN_LATIN_RE.search(q):
        return False
    englishish = bool(_ENGLISH_HINT_RE.search(q)) or (q.strip().isalpha() and len(q.strip()) <= 4)
    if not englishish and len(q.split()) > 1:
        return False
    return bool(_FOREIGN_LATIN_RE.search(a))


def same_script(question: str, answer: str) -> bool:
    """True when answer does not introduce a foreign prose script/language."""
    q_scripts = scripts_present(question)
    if not q_scripts:
        return True
    a_scripts = scripts_present(answer)
    if not a_scripts:
        # numbers-only / punctuation answers are fine in any language
        return True
    # Reject Arabic/CJK/Cyrillic prose when the question never used that script
    if (a_scripts & _PROSE_SCRIPTS) - q_scripts:
        return False
    q = dominant_script(question)
    if q is None:
        return True
    # Arabic/CJK question must keep that script (pure English is wrong)
    if q in _PROSE_SCRIPTS:
        return q in a_scripts
    if latin_language_leak(question, answer):
        return False
    return True


def ensure_answer_language(
    question: str,
    answer: str,
    *,
    rewrite: Callable[[str, str], str],
    fallback: str | None = None,
) -> str:
    """If ``answer`` drifted into another script/language, rewrite once.

    On second mismatch, prefer ``fallback`` over shipping the wrong language.
    """
    if not answer or same_script(question, answer):
        return answer
    rewritten = (rewrite(question, answer) or "").strip()
    if rewritten and same_script(question, rewritten):
        return rewritten
    if fallback is not None and str(fallback).strip():
        return str(fallback).strip()
    return answer
