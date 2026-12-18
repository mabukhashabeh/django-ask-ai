"""Execution guardrails: cost gating, statement timeouts, row collapse, cache.

PostgreSQL gets EXPLAIN-cost gating and SET LOCAL statement_timeout.
MySQL/MariaDB fall back to row-estimate gating and max_execution_time.
SQLite (dev/test) degrades gracefully: no cost gate, no timeout.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from django.db import OperationalError, connections, transaction
from django.db.models import QuerySet

from ..conf import ask_settings
from ..exceptions import AskConfirmError, AskCostError, AskQueryTimeoutError


@dataclass
class ExecutionResult:
    payload: Any  # scalar, dict, or list of rows (already collapsed)
    kind: str  # scalar|rows|collapsed_count|queryset
    row_count: int | None = None
    estimated_cost: float | None = None
    cached: bool = False
    queryset: QuerySet | None = field(default=None, repr=False)
    # released policy-aggregate groups for AskLog (engine/differencing.py)
    aggregate_groups: list[dict[str, Any]] | None = None


def _connection() -> Any:
    return connections[ask_settings.DATABASE_ALIAS]


def estimate_query_cost(queryset: QuerySet) -> float | None:
    """EXPLAIN-derived cost on Postgres; row estimate elsewhere; None on SQLite."""
    connection = _connection()
    vendor = connection.vendor
    try:
        sql, params = queryset.query.sql_with_params()
    except Exception:  # noqa: BLE001 - non-SELECT-able querysets (aggregates handled below)
        return None

    if vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute(f"EXPLAIN (FORMAT JSON) {sql}", params)
            plan = cursor.fetchone()[0]
            if isinstance(plan, str):
                plan = json.loads(plan)
            return float(plan[0]["Plan"]["Total Cost"])
    if vendor in ("mysql",):
        with connection.cursor() as cursor:
            cursor.execute(f"EXPLAIN {sql}", params)
            rows = cursor.fetchall()
            # column 9 is "rows" in traditional EXPLAIN output
            estimate = 0.0
            for row in rows:
                try:
                    estimate += float(row[9] or 0)
                except (IndexError, TypeError, ValueError):
                    continue
            return estimate
    return None  # sqlite and friends: no gate


def gate_cost(queryset: QuerySet, *, confirm: bool = False) -> float | None:
    """Raise when the plan exceeds cost gates.

    Soft gate: ``CONFIRM_ABOVE_COST`` (when below ``MAX_QUERY_COST``) requires
    ``confirm=True``. Hard gate: ``MAX_QUERY_COST`` always refuses.
    """
    hard = float(ask_settings.MAX_QUERY_COST)
    soft = float(ask_settings.CONFIRM_ABOVE_COST)
    cost = estimate_query_cost(queryset)
    if cost is None:
        return None
    if cost > hard:
        raise AskCostError(estimated_cost=cost, limit=hard)
    if soft < hard and cost > soft and not confirm:
        raise AskConfirmError(estimated_cost=cost, limit=soft)
    return cost


class statement_timeout:
    """Per-query timeout, applied locally, never globally."""

    def __init__(self) -> None:
        self.connection = _connection()
        self.timeout_ms = int(ask_settings.STATEMENT_TIMEOUT_MS)
        self._atomic: Any = None

    def __enter__(self) -> "statement_timeout":
        if self.connection.vendor == "postgresql" and self.timeout_ms > 0:
            self._atomic = transaction.atomic(using=ask_settings.DATABASE_ALIAS)
            self._atomic.__enter__()
            with self.connection.cursor() as cursor:
                cursor.execute("SET LOCAL statement_timeout = %s", [self.timeout_ms])
        elif self.connection.vendor == "mysql" and self.timeout_ms > 0:
            with self.connection.cursor() as cursor:
                cursor.execute("SET SESSION max_execution_time = %s", [self.timeout_ms])
        return self

    def __exit__(self, *exc_info: Any) -> None:
        if self._atomic is not None:
            self._atomic.__exit__(*exc_info)
        elif self.connection.vendor == "mysql" and self.timeout_ms > 0:
            with self.connection.cursor() as cursor:
                cursor.execute("SET SESSION max_execution_time = 0")
        exc = exc_info[1] if len(exc_info) > 1 else None
        if exc is not None and is_statement_timeout(exc):
            # an AskError, so ask() audits it (AskLog.error_class) and refuses
            raise AskQueryTimeoutError(timeout_ms=self.timeout_ms) from exc


# PostgreSQL query_canceled (statement_timeout); MySQL ER_QUERY_TIMEOUT
_PG_QUERY_CANCELED = "57014"
_MYSQL_QUERY_TIMEOUT = 3024


def is_statement_timeout(exc: BaseException) -> bool:
    """True when the database cancelled the query for running too long.

    Django wraps the driver error in ``django.db.OperationalError`` and keeps
    the driver's exception as ``__cause__``: psycopg2 sets ``pgcode``,
    psycopg 3 sets ``sqlstate``, MySQL puts the error number in ``args[0]``.
    Any other database error is left alone and propagates as before.
    """
    if not isinstance(exc, OperationalError):
        return False
    cause = exc.__cause__
    for attr in ("pgcode", "sqlstate"):
        if getattr(cause, attr, None) == _PG_QUERY_CANCELED:
            return True
    return bool(exc.args) and exc.args[0] == _MYSQL_QUERY_TIMEOUT


def _serialize_value(value: Any) -> Any:
    """Compact JSON-safe serialization for formatter payloads."""
    import datetime
    import decimal

    if isinstance(value, decimal.Decimal):
        return str(value)
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return str(value)
    if isinstance(value, dict):
        return {k: _serialize_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_serialize_value(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def execute_queryset(
    result: Any, *, excluded_fields: set[str], confirm: bool = False
) -> ExecutionResult:
    """Route the evaluated expression through cost gate, timeout, and collapse.

    ``result`` is whatever the frozen eval produced: a QuerySet, a model
    instance (first/last), a scalar (count/aggregate), or a dict.
    """
    max_rows = int(ask_settings.MAX_ROWS)

    if isinstance(result, QuerySet):
        cost = gate_cost(result, confirm=confirm)
        with statement_timeout():
            rows = list(result[: max_rows + 1])
        if len(rows) > max_rows:
            with statement_timeout():
                total = result.count()
            return ExecutionResult(
                payload={"row_count": total, "note": f"more than {max_rows} rows; collapsed"},
                kind="collapsed_count",
                row_count=total,
                estimated_cost=cost,
                queryset=result,
            )
        cleaned = [_strip_excluded(row, excluded_fields) for row in rows]
        return ExecutionResult(
            payload=_serialize_value(cleaned),
            kind="rows",
            row_count=len(cleaned),
            estimated_cost=cost,
            queryset=result,
        )

    if hasattr(result, "_meta"):  # single model instance
        data = {
            f.name: getattr(result, f.name, None)
            for f in result._meta.concrete_fields
            if f.name not in excluded_fields
        }
        return ExecutionResult(payload=_serialize_value(data), kind="rows", row_count=1)

    return ExecutionResult(payload=_serialize_value(result), kind="scalar")


def _strip_excluded(row: Any, excluded: set[str]) -> Any:
    if isinstance(row, dict):
        return {k: v for k, v in row.items() if k.split("__")[0] not in excluded}
    if hasattr(row, "_meta"):
        return {
            f.name: getattr(row, f.name, None)
            for f in row._meta.concrete_fields
            if f.name not in excluded
        }
    return row


# -- aggregate cache -----------------------------------------------------------


def cache_key(scope_name: str, question: str, schema_hash: str) -> str:
    normalized = " ".join(question.lower().split())
    material = f"{scope_name}|{normalized}|{schema_hash}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def cache_get(key: str) -> Any | None:
    from ..cache_store import get_json

    ttl = int(ask_settings.CACHE_AGGREGATES_S)
    if ttl <= 0:
        return None
    entry = get_json("aggregate", key)
    if not entry:
        return None
    payload = entry.get("payload")
    # never serve a poisoned empty answer (UI shows "No answer.")
    if not isinstance(payload, dict):
        return None
    answer = payload.get("answer")
    if not (isinstance(answer, str) and answer.strip()):
        return None
    return payload


def cache_set(key: str, payload: Any, schema_hash: str) -> None:
    import json

    from ..cache_store import set_json

    ttl = int(ask_settings.CACHE_AGGREGATES_S)
    if ttl <= 0:
        return
    if not isinstance(payload, dict):
        return
    answer = payload.get("answer")
    if not (isinstance(answer, str) and answer.strip()):
        return  # never cache blank answers
    try:
        json.dumps(payload)
    except (TypeError, ValueError):
        return  # only JSON-safe payloads are cacheable
    set_json(
        "aggregate",
        key,
        {"payload": payload, "schema_hash": schema_hash},
        timeout=ttl,
    )
