# Security model

Design rule: **the LLM is untrusted input, and so is everything it emits.**
No security property of this package depends on a prompt being obeyed.

## The pipeline and its gates

```
question
  │
  ├─ 1. scope resolution ........ code decides visibility (Groups)
  ├─ 2. context build ........... only visible schema is rendered
  ├─ 3. join pathfinding ........ BFS through visible models only
  ├─ 4. LLM translate ........... returns typed JSON, never executes
  ├─ 5. validate & execute
  │      ├─ raw-string denylist (defense in depth)
  │      ├─ AST node-type allowlist (no lambdas/comprehensions/f-strings…)
  │      ├─ root check: must start <Model>.objects, Model in scope
  │      ├─ method / callable / lookup-path allowlists
  │      ├─ frozen eval: {"__builtins__": {}} + scoped models only
  │      ├─ row filter wraps the queryset BEFORE terminal calls
  │      ├─ EXPLAIN cost gate, statement timeout, MAX_ROWS collapse
  │      └─ excluded fields stripped from result payloads
  └─ 6. LLM format .............. sees aggregates / capped sample only
```

Any gate failing produces a friendly refusal, an `AskLog` row with the
error class, and (for the first validation failure) one self-repair
round-trip where the model sees its own error.

## What the LLM sees

- Model names, field names/types, choices, `help_text`, docstrings,
  `ask_business` notes, your glossary and rules, routed doc chunks.
- For `instance.ask_about()`: that single record's values, PII-stripped —
  the one deliberate row-value exception, opted into per call. The record
  is filtered like a query result: scope excludes and condition-only /
  aggregate-only fields are left out, and so is any relation (forward or
  reverse) to a model the user's scope cannot see, including models without
  `view_<model>` permission. A record of a model the scope cannot see is
  not rendered at all, and neither is a record outside the scope's
  `row_filter` or the `OBJECT_PERMISSIONS` filter: the row must be one that
  `ask()` could return to the same user. `explain_record()` applies the same
  rules and refuses ("I can't describe this record for you.") when the
  record's model is hidden, the row is outside the user's row filter or
  object permissions, or the user's scope cannot be resolved.
- Hidden and nonexistent names get the same refusal: a field or model that
  is excluded, PII, outside the scope or behind a missing view permission is
  reported exactly like a name that does not exist, to the user and to the
  model in the repair round (`tests/security/test_no_existence_oracle.py`).
- **Never**: source code, settings values, connection strings, excluded or
  PII fields, models outside the scope, or query result rows beyond the
  capped/stripped payload used to phrase the answer.

## What execution can do

Read. Only read. The validator has no allowlisted write method, `eval` runs
without builtins so `__import__`/`open`/`getattr` do not exist, and dunder
access is rejected at both the string and AST level. The injection corpus
(`tests/security/corpus.txt`, 150+ hostile expressions) runs in CI — a
single passing entry fails the build, and the corpus only grows.

Projections must name their fields. `values()` and `values_list()` called
with no field names select every concrete column, and their tuple rows and
single-dict results (`values().first()`) are not shaped like the model rows
that hidden-field stripping works on, so the validator refuses them
(`matched_pattern="whole-row"`). Named fields go through the normal
lookup-path check, so a hidden field can only be returned by naming it, and
naming it is refused.

`*` is allowed for arithmetic (`F("total") * 2`), but not on a string, list
or tuple literal. `"a" * 100_000_000` or `["a"] * 10**8` would be built in
the application process while the expression is evaluated, before the ORM
sees it, so a short expression could allocate hundreds of megabytes. The
validator refuses any `*` whose operand is, or is built from, such a literal
(`matched_pattern="sequence-repetition"`), both for the whole expression and
for terminal-call arguments the executor evaluates separately.

## Entry points

Every way into the engine is listed in
`tests/security/test_entry_point_coverage.py`, and an AST scan fails the
build when a new call to `Pipeline().run`, `Pipeline()._replay_library` or
`explain_record` appears that is not listed there.

| Kind | Entry points | Who picks the scope |
| --- | --- | --- |
| User-bound | `ask()`, `Model.objects.ask()`, `instance.ask_about()`, `explain_record()` / `ask_explain_record()`, widget view, DRF `AskView`, admin ask + explain, MCP stdio (`call_ask_tool`), MCP HTTP (via `call_ask_tool`) | The signed-in user's Groups and permissions; must pass `user=` |
| Operator | `manage.py ask_ai` (REPL), `manage.py ask_eval`, scheduled asks, anomaly snapshots | Server configuration or the CLI; must pass `user=None` literally |

The same scenarios run through every user-bound surface: the scope's row
filter applies, a model outside the scope is refused and never shown, and
a `scope` or `user` sent in the request payload is ignored (or refused, on
MCP). Record surfaces refuse a record outside the user's rows.

## Auditing

`AskLog` records user, scope, surface, question (+hash), output type,
generated expression, token counts, duration, block stage, and error class.
Token-authenticated surfaces (MCP over HTTP) also record the OAuth
`client_id`, the token subject and its issuer, never the token itself.
Data answers also store their answer receipt (`AskLog.receipt`, JSON): the
model, filters, period, grouping, scope and row count the user was shown,
so a reviewer can see which reading of a question was answered without
re-parsing `generated_expression`. Blocked, cached and non-data answers
store none. Like the public receipt, it never contains the scope's row
filter, only that one applied.
Tokens from an issuer outside `expected_issuers` are refused before the
user is resolved (on by default for the built-in `username_from_subject`).
Prompt/response bodies are stored only with `AUDIT_STORE_PROMPTS = True`.
By default a failed `AskLog` write is skipped so that auditing never breaks
answering. With `AUDIT_REQUIRED = True` auditing fails closed instead: the
pipeline checks that `AskLog` is reachable before any data is read (and
refuses with `blocked_stage="audit"` if not), and an answer whose `AskLog`
row could not be written is withheld (no text, rows, queryset, chart or
receipt). It needs `AUDIT = True`.
Scopes with a `differencing_window` also store, per released aggregate over
an aggregate-only field, the primary keys of the rows it combined
(`AskLog.aggregate_groups`), and refuse a later aggregate whose rows differ
from one of them by fewer than `min_group_size` (see
[scopes](scopes.md#differencing-guard-opt-in)).
The admin view is read-only.

## Threat notes

- **Prompt injection via field values**: query *results* are shown to the
  formatting model, so a malicious row could try to steer the phrasing of
  an answer. It cannot reach execution — the formatter's output is plain
  text, never run. Keep `MAX_ROWS` conservative for untrusted-content models.
- **Provider trust**: context (schema + business vocabulary) leaves your
  process when using cloud providers. Use Ollama or a private endpoint if
  that metadata is itself sensitive.
- **Cost abuse**: throttle the API (`API_THROTTLE_RATE`), cap
  `MAX_QUERY_COST`, and keep the aggregate cache on.
