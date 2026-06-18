"""Question -> relevant models. Deterministic lexical scorer.

Pure function of (question, index, glossary); no LLM involved, so routing is
free and testable. An embeddings router can be plugged in later via
``ASK_AI["ROUTER"] = "embeddings"``.
"""

from __future__ import annotations

import re
import unicodedata

from .schema import ModelInfo

_WORD_RE = re.compile(r"[\w]+", re.UNICODE)

_STOPWORDS = frozenset(
    "the a an of in on for with and or to is are was were how many much what which "
    "who when where show me all any this that these those last first per by from "
    "count total number list give tell".split()
)

# Arabic function words (same role as English _STOPWORDS — not project-specific)
_ARABIC_STOPWORDS = frozenset(
    "في من على إلى الى عن مع هذا هذه ذلك تلك التي الذي الذين ما ماذا هل كم "
    "عدد كل أي اى او أو و ثم قد كان تكون يكون ليس بين لدى عند حيث كما "
    "بعد قبل خلال حول غير فقط أيضا ايضا".split()
)

_ARABIC_LETTER = re.compile(r"[\u0600-\u06FF]")


def _strip_arabic_affixes(token: str) -> str:
    """Normalize Arabic clitics so field verbose_names match user wording.

    Handles the definite article ال and common one-letter prefixes (و/ب/ك/ل).
    Generic Arabic orthography — not tied to any app's domain vocabulary.
    """
    if not _ARABIC_LETTER.search(token):
        return token
    if len(token) > 4 and token.startswith(("وال", "بال", "كال", "لل")):
        token = token[3:]
    elif len(token) > 3 and token.startswith("ال"):
        token = token[2:]
    elif len(token) > 3 and token[0] in "وبكلف" and _ARABIC_LETTER.search(token[1:]):
        token = token[1:]
    return token


def _normalize(token: str) -> str:
    token = unicodedata.normalize("NFKC", token).lower()
    token = _strip_arabic_affixes(token)
    # crude stemmer: strip common English suffixes
    for suffix in ("ies", "es", "s", "ing", "ed"):
        if token.endswith(suffix) and len(token) - len(suffix) >= 3:
            return token[: -len(suffix)]
    return token


def tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    for raw in _WORD_RE.findall(text):
        norm = _normalize(raw)
        if not norm or norm in _STOPWORDS or norm in _ARABIC_STOPWORDS:
            continue
        tokens.append(norm)
        # keep the surface form too (vocab may store either affixed or bare)
        if _ARABIC_LETTER.search(raw):
            bare = unicodedata.normalize("NFKC", raw).lower()
            if bare != norm and bare not in _ARABIC_STOPWORDS:
                tokens.append(bare)
    return tokens


def _camel_split(name: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name)


def _model_terms(info: ModelInfo) -> dict[str, float]:
    """Weighted vocabulary for one model."""
    terms: dict[str, float] = {}

    def add(text: str, weight: float) -> None:
        for tok in tokenize(text.replace("_", " ")):
            terms[tok] = max(terms.get(tok, 0.0), weight)

    # a question token equal to the WHOLE model name outranks models that
    # merely contain the term ("how many orders?" -> Order, not B2B_Order)
    whole = _normalize(re.sub(r"[\s_]+", "", info.model_name.lower()))
    if whole:
        terms[whole] = 10.0
    add(_camel_split(info.model_name), 3.0)
    add(info.verbose_name, 3.0)
    add(info.app_label, 1.5)
    add(info.docstring, 1.0)
    add(info.business_note, 1.0)
    for f in info.fields:
        add(f.name, 1.0)
        add(f.verbose_name, 0.75)
        for _value, label in f.choices:
            add(str(label), 0.5)
    return terms


def _within_one_edit(a: str, b: str) -> bool:
    """Damerau-Levenshtein distance <= 1 (one typo: swap, drop, add, or change).

    Cheap linear scan — only ever called for tokens of similar length.
    """
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la > lb:
        a, b, la, lb = b, a, lb, la
    i = 0
    while i < la and a[i] == b[i]:
        i += 1
    if la == lb:
        # substitution at i, or adjacent transposition
        if a[i + 1 :] == b[i + 1 :]:
            return True
        return i + 1 < la and a[i] == b[i + 1] and a[i + 1] == b[i] and a[i + 2 :] == b[i + 2 :]
    # insertion in b at i
    return a[i:] == b[i + 1 :]


def _fuzzy_hit(term: str, q_tokens: set[str]) -> bool:
    """Typo-tolerant match: one edit allowed for tokens long enough to be safe."""
    if len(term) < 5:
        return False
    return any(
        abs(len(tok) - len(term)) <= 1 and _within_one_edit(term, tok)
        for tok in q_tokens
        if len(tok) >= 4
    )


def route_question(
    question: str,
    index: list[ModelInfo],
    *,
    max_models: int,
    glossary: dict[str, str] | None = None,
) -> list[ModelInfo]:
    """Rank models by lexical overlap with the question; return top N.

    ``glossary`` maps business terms to model labels or synonyms, e.g.
    ``{"revenue": "shop.Order", "client": "customer"}``.
    """
    q_tokens = set(tokenize(question))
    if glossary:
        for term, target in glossary.items():
            term_tokens = set(tokenize(term))
            # whole phrase only — "customer order" must not fire on bare "order"
            if term_tokens and term_tokens <= q_tokens:
                q_tokens |= set(tokenize(str(target).replace(".", " ")))

    scored: list[tuple[float, ModelInfo]] = []
    for info in index:
        terms = _model_terms(info)
        score = 0.0
        for tok, weight in terms.items():
            if tok in q_tokens:
                score += weight
            elif weight >= 3.0 and _fuzzy_hit(tok, q_tokens):
                # typo tolerance only for strong terms (model/verbose names):
                # "odrers" still routes to Order, but weak terms can't
                # false-positive their way into scope
                score += weight * 0.8
        if score > 0:
            scored.append((score, info))

    scored.sort(key=lambda pair: (-pair[0], pair[1].label))
    return [info for _score, info in scored[:max_models]]
