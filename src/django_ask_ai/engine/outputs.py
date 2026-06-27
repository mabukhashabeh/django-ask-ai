"""Typed output contract: dataclasses + strict JSON parsing.

The translate call must return JSON of the shape
``{"type": <output type>, "value": ..., "explanation": str}``.
Providers without JSON mode get fenced-JSON extraction.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from ..exceptions import AskOutputError

OUTPUT_TYPES = frozenset(
    {
        "queryset_expr",
        "schema_lookup",
        "url_lookup",
        "migration_check",
        "code_snippet",
        "prose_answer",
        "refuse",
    }
)

OUTPUT_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "type": {"type": "string", "enum": sorted(OUTPUT_TYPES)},
        "value": {"type": "string"},
        "explanation": {"type": "string"},
    },
    "required": ["type", "value"],
}

_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)
_BARE_JSON_RE = re.compile(r"(\{.*\})", re.DOTALL)


@dataclass
class TypedOutput:
    type: str
    value: str
    explanation: str = ""


def extract_json(text: str) -> dict[str, Any]:
    """Pull one JSON object out of raw model output, fenced or bare."""
    text = text.strip()
    candidates: list[str] = []
    fenced = _FENCE_RE.search(text)
    if fenced:
        candidates.append(fenced.group(1))
    if text.startswith("{"):
        candidates.append(text)
    bare = _BARE_JSON_RE.search(text)
    if bare:
        candidates.append(bare.group(1))

    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    raise AskOutputError("Model output did not contain a JSON object.", raw=text[:500])


def parse_typed_output(text: str) -> TypedOutput:
    data = extract_json(text)
    output_type = data.get("type")
    if output_type not in OUTPUT_TYPES:
        raise AskOutputError(f"Unknown output type {output_type!r}.", raw=str(data)[:500])
    value = data.get("value")
    if value is None:
        raise AskOutputError("Output is missing 'value'.", raw=str(data)[:500])
    if not isinstance(value, str):
        value = json.dumps(value)
    return TypedOutput(
        type=output_type,
        value=value,
        explanation=str(data.get("explanation", "")),
    )
