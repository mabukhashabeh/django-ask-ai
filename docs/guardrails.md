# Guardrails

Everything a generated query can cost you — time, load, money, data volume —
has a configurable gate.

```python
ASK_AI = {
    "DATABASE_ALIAS": "replica",        # run asks on a read replica
    "MAX_QUERY_COST": 50_000,           # EXPLAIN cost ceiling (Postgres)
    "STATEMENT_TIMEOUT_MS": 4_000,      # per-query, SET LOCAL, never global
    "MAX_ROWS": 100,                    # larger list results collapse to a count
    "CACHE_AGGREGATES_S": 300,          # identical questions reuse answers
    "CONTEXT_TOKEN_BUDGET": 6_000,      # hard cap on prompt size
}
```

## Cost gating

Before executing a queryset, its plan is estimated:

- **PostgreSQL**: `EXPLAIN (FORMAT JSON)` total cost vs `MAX_QUERY_COST`.
- **MySQL/MariaDB**: row estimates summed from `EXPLAIN`.
- **SQLite**: no reliable estimator — the gate is skipped (dev/test DBs).

Over the limit → `AskCostError`, and the user-facing message says exactly
which setting to raise if the query was legitimate.

## Timeouts

Postgres gets `SET LOCAL statement_timeout` inside a transaction (affects
only that query); MySQL uses `max_execution_time`. A runaway join dies in
the database, not in your worker pool.

When the database stops a query at the limit, `ask()` returns a blocked
answer ("This question took too long to answer ... (limit 4 seconds)") and
the refusal is audited with `error_class="AskQueryTimeoutError"`. The
question is not sent back to the LLM for a repair round. Only timeouts are
converted (PostgreSQL SQLSTATE 57014, MySQL error 3024); any other
database error propagates unchanged. SQLite has no statement timeout.

## Row collapse

List-style results are capped at `MAX_ROWS`. Anything bigger is collapsed
to `{"row_count": N}` — the answer becomes "There are 4,182 matching
orders" instead of a data dump, and the formatting LLM never receives
thousands of rows (of your data *or* your tokens).

## Caching

Aggregate answers are cached in Django's cache (`ASK_AI["CACHE_ALIAS"]`)
keyed on `scope + normalized question + schema hash`. Migrations change the
schema hash, so caches self-invalidate on deploy. Set `CACHE_AGGREGATES_S`
to `0` to disable.

When EXPLAIN cost is above `CONFIRM_ABOVE_COST` but below `MAX_QUERY_COST`,
the pipeline refuses with `needs_confirmation=True`. Re-ask with
`confirm=True` (trusted surfaces / code) to proceed.

## Token budget

Context is assembled in priority order — matched-model schemas, glossary,
rules, registries, doc chunks, Tier-0 index — and lower-priority sections
are dropped (and recorded as dropped) when the budget would overflow. Cost
per question scales with the question, not with project size: a 400-model
project and a 10-model project pay roughly the same tokens for
"how many orders yesterday?".
