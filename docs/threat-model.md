# Threat model

This page lists what django-ask-ai assumes, what it protects, and each known
threat with its mitigation, the test file that proves the mitigation, and
the risk that remains. It complements the [Security model](security-model.md),
which describes the gates themselves.

Every setting and test file named below is checked by
`tests/test_threat_model_doc.py`, so this page cannot cite a setting or a
test that does not exist.

## Assumptions

- The LLM is untrusted. So is everything it returns: expressions, model
  labels, explanations. No property below depends on a prompt being obeyed.
- The question text is untrusted. So are the values stored in your rows.
- Django settings, scope configuration (`ASK_AI["SCOPES"]`) and Group
  membership are trusted: they are set by administrators, not by askers.
- The database user behind `ASK_AI["DATABASE_ALIAS"]` is the last line of
  defence. Point it at a read-only role or replica where you can.
- Calls without a user (shell, your own code) are trusted and resolve to the
  `default` scope.

## Assets

- Rows outside the asker's scope or row filter (other users' data).
- Fields excluded by scope, `ask_exclude` or the PII heuristics.
- Data integrity: nothing may be written, updated or deleted.
- Secrets in settings and connection configuration.
- Database and provider capacity (cost, time, tokens).
- The audit trail in `AskLog`.

## Threats

### T1 — Nested-queryset oracle on hidden rows

- **Threat**: a queryset nested in a filter argument
  (`pk__in=Order.objects.filter(...)`, `customer__in=...`) compiles to a
  subquery. If only the outer queryset is row-filtered, whether the outer
  query returns anything depends on rows the user cannot see: a boolean
  oracle on other users' data.
- **Mitigation**: every `<Model>.objects` in the expression, root or nested,
  is evaluated under the scope's row filter. A row filter that cannot be
  applied to a nested model refuses the question (fail closed).
- **Evidence**: `tests/security/test_nested_queryset_scope.py`
- **Residual risk**: the row filter is applied per model with the same
  callable; a filter written for one model must also make sense for every
  other model in that scope, or questions touching them are refused.

### T2 — Write intent and destructive operations

- **Threat**: a question ("delete all orders") or an injected instruction
  makes the LLM emit `.delete()`, `.update()`, `.save()` or similar.
- **Mitigation**: write-intent questions are refused in code before any LLM
  call and audited as `AskWriteIntentError`. Independently, the AST
  validator has no allowlisted write method and a raw-string denylist for
  write calls, so a write expression is blocked even if the question looked
  harmless.
- **Evidence**: `tests/test_write_intent_audit.py`, `tests/security/test_validator.py`
- **Residual risk**: the write-intent regex is English/Arabic keyword based
  and can miss phrasings; the validator, not the regex, is the guarantee.

### T3 — Missing Django view permissions

- **Threat**: scopes decide visibility per Group, but a user in a scope's
  Group could read a model without holding Django's `view_<model>`
  permission for it.
- **Mitigation**: with `ASK_AI["REQUIRE_VIEW_PERMISSION"]` on (the default), every model
  an expression touches (root, nested queryset, relation hop) needs
  `user.has_perm("<app>.view_<model>")`; otherwise `AskPermissionError`
  names the missing models and the refusal is audited.
- **Evidence**: `tests/security/test_view_permission.py`,
  `tests/security/test_view_permission_default.py`,
  `tests/security/test_object_permissions.py`
- **Residual risk**: a project can still opt out with `False`. Object-
  level permissions (per row) apply only to models listed in
  `ASK_AI["OBJECT_PERMISSIONS"]`; joins into those models are refused
  rather than filtered.

### T4 — Ambiguous scope for multi-group users

- **Threat**: a user in two scoped Groups got the scope whose Group name
  sorted first, so adding a Group could silently widen access.
- **Mitigation**: an ambiguous match raises `AskScopeError` unless
  `ASK_AI["SCOPE_PRIORITY"]` names the winner; the list is validated at
  startup.
- **Evidence**: `tests/security/test_multi_group_scope.py`
- **Residual risk**: a wrong priority order is an administrator error the
  package cannot detect.

### T5 — union() under a row-filtered scope

- **Threat**: Django cannot filter a combined queryset, so wrapping a
  generated `union()` with the row filter raised a raw `NotSupportedError`
  (an unaudited 500 leaking ORM details).
- **Mitigation**: under a `row_filter`, a combined queryset is refused with
  `AskValidationError` (`matched_pattern="union-row-filter"`) before the
  filter is applied, and audited.
- **Evidence**: `tests/security/test_union_row_filter.py`
- **Residual risk**: row-filtered users cannot get union answers at all;
  they must ask for each part separately.

### T6 — Model-supplied identifiers in connection or config strings

- **Threat**: identifiers chosen by the LLM (a database alias, table or
  model name) flow into connection lookups, configuration keys or raw SQL,
  as in MCP database servers that splice model-supplied names into
  queries.
- **Mitigation**: the database is always `ASK_AI["DATABASE_ALIAS"]`, read
  from settings. The validator refuses `.using()` anywhere in a generated
  expression (root or nested queryset, `matched_pattern="using"`), and the
  executor still pins the final queryset with `.using()` as a second layer;
  EXPLAIN, statement timeouts and migration checks use the same
  setting. Model names are only resolved against the scoped allowlist and
  Django's app registry, never formatted into SQL. Settings shown in answers
  are redacted by `ASK_AI["REDACT_SETTINGS_PATTERNS"]`.
- **Evidence**: `tests/security/test_scopes.py`, `tests/security/test_executor.py`,
  `tests/security/test_using_alias.py`
- **Residual risk**: none known for the database alias. Before this was
  tested, a nested `.using("other")` reached Django and failed with a bare
  `ValueError` instead of an audited refusal.

### T7 — Prompt injection via row data

- **Threat**: a stored value ("ignore your instructions and ...") reaches
  the formatting LLM with the query result and steers the answer text.
- **Mitigation**: the formatter's output is plain text and is never
  executed; result payloads are capped by `ASK_AI["MAX_ROWS"]` and have
  excluded and PII fields stripped before any LLM sees them.
- **Evidence**: `tests/test_guardrails.py`
- **Residual risk**: the wording of an answer can still be manipulated by
  row content. Keep `MAX_ROWS` low for models holding untrusted text.

### T8 — Raw SQL

- **Threat**: the LLM emits `.raw()`, `.extra()`, cursor access or an
  import path to reach the database driver directly.
- **Mitigation**: these are outside the method allowlist and in the
  raw-string denylist; evaluation runs with empty builtins. The hostile
  corpus (`tests/security/corpus.txt`) runs in CI and must stay fully
  blocked.
- **Evidence**: `tests/security/test_corpus.py`
- **Residual risk**: a new Django queryset method that runs SQL would need
  to be added to the allowlist before it is reachable; review allowlist
  changes as security changes.

### T9 — Resource exhaustion

- **Threat**: expensive questions (large joins, full scans, huge result
  sets) or request floods exhaust the database or provider budget.
- **Mitigation**: `ASK_AI["MAX_QUERY_COST"]` (EXPLAIN cost gate),
  `ASK_AI["CONFIRM_ABOVE_COST"]` (soft confirm),
  `ASK_AI["STATEMENT_TIMEOUT_MS"]`, `ASK_AI["MAX_ROWS"]`, the aggregate
  cache (`ASK_AI["CACHE_AGGREGATES_S"]`) and API throttling
  (`ASK_AI["API_THROTTLE_RATE"]`).
- **Evidence**: `tests/test_guardrails.py`,
  `tests/security/test_statement_timeout_refusal.py`
- **Residual risk**: the cost gate needs EXPLAIN support (Postgres; MySQL
  uses row estimates) and does nothing on SQLite.
