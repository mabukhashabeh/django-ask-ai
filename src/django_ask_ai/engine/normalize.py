"""Light question cleanup before intent / library / translate.

Fixes common typos and spaced words so "tot al numbers of orders" and
"canclled" still reach the data path. Never invents domain terms — only
repairs spelling against known choice values and a small English word list.
"""

from __future__ import annotations

import re
from typing import Any

# Generic English repairs only — never invent host domain terms.
# Status/choice typos are fixed from live ``_meta.choices`` via choice_vocab.
_SPACED_WORDS = (
    (r"\btot\s+als?\b", "total"),
    (r"\bnum\s+bers?\b", "numbers"),
    (r"\bnum\s+ber\b", "number"),
    (r"\bhow\s*many\b", "how many"),
    (r"\bstruc\s*ture\b", "structure"),
    (r"\bpro\s*ject\b", "project"),
    (r"\brelati\s*ons?\b", "relations"),
    (r"\breations?\b", "relations"),  # typo: reation/reations
    (r"\brelaton\b", "relation"),
    (r"\brelatinship\b", "relationship"),
)


def normalize_question(
    question: str,
    *,
    model: type | None = None,
    choice_vocab: set[str] | None = None,
) -> str:
    q = " ".join((question or "").split())
    if not q:
        return q
    out = q
    for pattern, repl in _SPACED_WORDS:
        out = re.sub(pattern, repl, out, flags=re.IGNORECASE)

    vocab = set(choice_vocab or ())
    if model is not None:
        vocab |= _choices_from_model(model)
    if vocab:
        out = _fix_choice_typos(out, vocab)
    return out


def choice_vocab_from_scope(resolved: Any) -> set[str]:
    """Collect choice values/labels from every model visible in the scope."""
    vocab: set[str] = set()
    try:
        infos = resolved.visible_index()
    except Exception:  # noqa: BLE001
        return vocab
    for info in infos:
        for f in getattr(info, "fields", ()) or ():
            for value, label in getattr(f, "choices", None) or ():
                vocab.add(str(value).lower())
                vocab.add(str(label).lower())
    return vocab


def entity_nouns_from_scope(resolved: Any) -> set[str]:
    """Collect model names / verbose names visible in the scope."""
    nouns: set[str] = set()
    try:
        infos = resolved.visible_index()
    except Exception:  # noqa: BLE001
        return nouns
    skip = {"admin", "auth", "contenttypes", "sessions"}
    for info in infos:
        if getattr(info, "app_label", "") in skip:
            continue
        for raw in (
            getattr(info, "model_name", ""),
            getattr(info, "verbose_name", ""),
            str(getattr(info, "label", "")).split(".")[-1],
        ):
            n = str(raw or "").lower().strip()
            if len(n) >= 3:
                nouns.add(n)
                if not n.endswith("s"):
                    nouns.add(n + "s")
    return nouns


def _choices_from_model(model: type) -> set[str]:
    from ..introspect.schema import build_model_info

    info = build_model_info(model)
    choices: set[str] = set()
    for f in info.fields:
        for value, label in f.choices or ():
            choices.add(str(value).lower())
            choices.add(str(label).lower())
    return choices


def _fix_choice_typos(question: str, choices: set[str]) -> str:
    if not choices:
        return question

    parts = re.split(r"(\W+)", question)
    fixed: list[str] = []
    for part in parts:
        low = part.lower()
        if len(low) < 4 or not low.isalpha():
            fixed.append(part)
            continue
        if low in choices:
            fixed.append(part)
            continue
        # 2 edits for short status tokens too (opne→open, dilvered→delivered)
        max_edits = 2 if len(low) >= 4 else 1
        match = _closest(low, choices, max_edits=max_edits)
        fixed.append(match if match else part)
    return "".join(fixed)


def _closest(token: str, candidates: set[str], *, max_edits: int = 1) -> str | None:
    """Return a unique closest candidate within ``max_edits``."""
    best: list[tuple[int, str]] = []
    for cand in candidates:
        if abs(len(cand) - len(token)) > max_edits:
            continue
        d = _edits(token, cand, limit=max_edits)
        if d <= max_edits:
            best.append((d, cand))
    if not best:
        return None
    best.sort()
    # unique winner at the smallest distance
    top = [c for d, c in best if d == best[0][0]]
    return top[0] if len(top) == 1 else None


def _edits(a: str, b: str, *, limit: int = 2) -> int:
    if a == b:
        return 0
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
        if min(prev) > limit:
            return limit + 1
    return prev[-1]
