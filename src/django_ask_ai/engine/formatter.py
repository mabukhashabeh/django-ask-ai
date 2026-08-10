"""Result -> human answer (second LLM call, aggregate-only payload)."""

from __future__ import annotations

import json
from typing import Any

from ..conf import ask_settings
from ..providers.router import complete_for_task
from .language import ensure_answer_language, same_script
from .prompts import get_prompts


def trim_payload(payload: Any, *, max_chars: int = 4000) -> str:
    """Serialize the payload compactly, hard-capped in size."""
    text = json.dumps(payload, ensure_ascii=False, default=str)
    if len(text) > max_chars:
        text = text[:max_chars] + "…(truncated)"
    return text


def _numbers_in(text: str) -> set[str]:
    import re

    return {n.replace(",", "") for n in re.findall(r"\d[\d,]*\.?\d*", text)}


def _as_number(value: Any) -> int | float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, str):
        text = value.strip().replace(",", "")
        if not text:
            return None
        try:
            return float(text) if "." in text else int(text)
        except ValueError:
            return None
    # Decimal, etc.
    try:
        from decimal import Decimal

        if isinstance(value, Decimal):
            return float(value) if value % 1 else int(value)
    except Exception:  # noqa: BLE001
        pass
    return None


def _scalar_faithful(payload: Any, answer: str) -> bool:
    """True unless a numeric payload (scalar or flat aggregate) was misquoted."""
    if isinstance(payload, dict):
        values = list(payload.values())
    else:
        values = [payload]
    numerics = [_as_number(v) for v in values]
    if any(n is None for n in numerics) or not numerics:
        return True
    seen = _numbers_in(answer)
    return all((f"{v:g}" if isinstance(v, float) else str(v)) in seen for v in numerics)


def rewrite_in_question_language(question: str, bad_answer: str) -> str:
    """Translate/rewrite text into the question's language without adding facts."""
    response, _alias = complete_for_task(
        "format",
        system=(
            "Rewrite the answer in the SAME language and writing system as the "
            "question. Keep EVERY fact exactly — field names, choice values, "
            "counts, and URLs must survive unchanged. Do not invent business "
            "meaning, synonyms for statuses, or fields that are not in the text. "
            "Output only the rewritten answer."
        ),
        user=f"Question: {question}\nAnswer to rewrite: {bad_answer}\nRewritten:",
        max_tokens=1024,
    )
    return response.text.strip()


def format_answer(
    question: str,
    payload: Any,
    explanation: str = "",
) -> tuple[str, int, int]:
    """Return (answer, tokens_in, tokens_out)."""
    prompts = get_prompts(str(ask_settings.PROMPT_VERSION))
    response, _alias = complete_for_task(
        "format",
        system=prompts["format_system"],
        user=prompts["format_user"].format(
            question=question,
            payload=trim_payload(payload),
            explanation=explanation or "n/a",
        ),
        max_tokens=512,
    )
    answer = response.text.strip()
    tokens_in, tokens_out = response.tokens_in, response.tokens_out
    plain = humanize_data_answer(question, payload)
    # LLMs sometimes garble digits; a wrong number is worse than a plain one
    if not _scalar_faithful(payload, answer) or _looks_garbled(answer) or _leaks_orm(answer):
        answer = plain
    elif not same_script(question, answer):
        answer = ensure_answer_language(
            question,
            answer,
            rewrite=rewrite_in_question_language,
            fallback=plain,
        )
    elif _is_bare_number(answer):
        # "550" alone feels broken in chat — wrap with the user's phrasing
        answer = plain
    return answer, tokens_in, tokens_out


def _leaks_orm(text: str) -> bool:
    """True when the answer exposes ORM/SQL that end users should not see."""
    import re

    return bool(
        re.search(
            r"(?i)\.objects\.|\bSELECT\b|\bDELETE\s+FROM\b|\bUPDATE\s+\w+\s+SET\b|"
            r"timezone\.localdate|__date=",
            text or "",
        )
    )


def _looks_garbled(text: str) -> bool:
    """Catch broken free-model prose (markdown soup, token loops)."""
    import re

    t = text or ""
    if t.count("**") >= 4 or t.count("__") >= 4:
        return True
    if re.search(r"(?i)\b(\w+)(?:\s+\1){3,}\b", t):
        return True
    if re.search(r"(?i)\bthe(?:\s+the){3,}\b", t):
        return True
    return False


def _is_bare_number(text: str) -> bool:
    import re

    return bool(re.fullmatch(r"[\d,]+(?:\.\d+)?", (text or "").strip()))


def fallback_answer(payload: Any) -> str:
    """Deterministic plain rendering when the format backend is down."""
    if payload is None:
        return "0"
    if isinstance(payload, bool):
        return "Yes." if payload else "No."
    if isinstance(payload, (int, float)):
        return str(payload)
    if isinstance(payload, dict) and set(payload) == {"row_count", "note"}:
        return f"{payload['row_count']} matching records."
    # aggregate(v=Sum(...)) → {"v": "400"} / {"v": null} — never show raw JSON
    if isinstance(payload, dict) and payload:
        values = list(payload.values())
        if len(values) == 1:
            v = values[0]
            if v is None:
                return "0"
            if isinstance(v, (int, float, str)) and not isinstance(v, bool):
                return str(v)
        if all(isinstance(v, (int, float, str, type(None))) for v in values):
            return ", ".join(f"{k}={0 if v is None else v}" for k, v in payload.items())
    if isinstance(payload, list) and payload and isinstance(payload[0], dict):
        # group-by rows: status=paid n=3
        lines = []
        for row in payload[:40]:
            bits = [f"{k}={v}" for k, v in row.items()]
            lines.append(", ".join(bits))
        return "\n".join(lines) if lines else "No rows."
    return trim_payload(payload, max_chars=1000)


def humanize_data_answer(question: str, payload: Any) -> str:
    """Project-agnostic sentence from the user's phrasing + the number.

    Used when the format model is down, returns a bare digit, or drifts language.
    Does not invent units/currencies — only restates the question as a label.
    """
    import re

    value = fallback_answer(payload)
    phrase = " ".join((question or "").strip().rstrip("?.!").split())
    if not phrase or len(phrase) > 100:
        return value if value.endswith(".") else f"{value}."
    phrase = (
        re.sub(
            r"(?i)^(what\s+is\s+(the\s+)?|what's\s+(the\s+)?|how\s+many\s+|how\s+much\s+)",
            "",
            phrase,
        ).strip()
        or phrase
    )
    label = phrase[0].upper() + phrase[1:] if phrase else "Result"
    return f"{label}: {value}."


def humanize_library_answer(
    question: str,
    payload: Any,
    *,
    description: str = "",
    source: str = "",
) -> str:
    """Short natural sentence for metric/temporal/certified numbers."""
    value = fallback_answer(payload)
    desc = (description or "").strip().rstrip(".")
    if source == "temporal":
        return f"{value}." if value.endswith(".") else f"There are {value}."
    if desc and value:
        # "Number of paid orders: 2" → "There are 2 paid orders." when possible
        low = desc.lower()
        if low.startswith("number of ") or low.startswith("total number of "):
            noun = desc.split(" of ", 1)[-1]
            try:
                n = float(str(value).replace(",", ""))
                singular = abs(n - 1) < 1e-9
            except ValueError:
                singular = False
            # Singularize the head noun only:
            #   "employees on leave" → first word (prep phrase after)
            #   "overdue loans" / "paid orders" → last word (adj + noun)
            if singular:
                bits = noun.split()
                if len(bits) >= 2 and bits[1].lower() in {
                    "on",
                    "in",
                    "with",
                    "for",
                    "of",
                    "from",
                    "by",
                    "at",
                    "under",
                    "without",
                }:
                    idx = 0
                else:
                    idx = len(bits) - 1
                head = bits[idx]
                if head.endswith("s") and not head.endswith("ss"):
                    bits[idx] = head[:-1]
                    noun = " ".join(bits)
            verb = "is" if singular else "are"
            return f"There {verb} {value} {noun}."
        if low.startswith("sum of ") or low.startswith("total"):
            return f"{desc}: {value}."
        return f"{desc}: {value}."
    return value
