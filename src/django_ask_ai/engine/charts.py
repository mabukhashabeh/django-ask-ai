"""Chart-ready payloads from aggregate / values() results — no LLM."""

from __future__ import annotations

from typing import Any


def chart_from_payload(payload: Any) -> dict[str, Any] | None:
    """If payload looks like a group-by series, return a chart envelope."""
    if not isinstance(payload, list) or not payload:
        return None
    if not all(isinstance(row, dict) for row in payload):
        return None
    if len(payload) > 50:
        return None

    keys = list(payload[0].keys())
    if len(keys) < 2:
        return None

    # prefer a numeric measure column
    def _is_number(v: Any) -> bool:
        return isinstance(v, (int, float)) and not isinstance(v, bool)

    measure = None
    for key in keys:
        if all(_is_number(row.get(key)) for row in payload):
            measure = key
            break
    if measure is None:
        return None
    label_key = next((k for k in keys if k != measure), None)
    if label_key is None:
        return None

    labels = [str(row.get(label_key, "")) for row in payload]
    values = [row.get(measure) for row in payload]
    chart_type = "pie" if len(payload) <= 8 else "bar"
    return {
        "type": chart_type,
        "labels": labels,
        "values": values,
        "label_key": label_key,
        "value_key": measure,
    }
