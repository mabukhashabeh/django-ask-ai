# Security Policy

## Model

`django-ask-ai` treats every LLM output as hostile input. The security
boundary is enforced in Python, never in a prompt:

1. **Schema filtering before the LLM** — a scope decides which models and
   fields exist. Excluded/PII fields and relations to invisible models are
   removed from context, from the validator's path allowlist, and from
   result payloads.
2. **Allowlist AST validation** — generated expressions are parsed and every
   node, name, attribute, queryset method, callable, lookup path, and
   subscript is checked against allowlists. Writes, raw SQL, dunders,
   comprehensions, lambdas, f-strings, and unknown names are rejected.
3. **Frozen execution** — validated code runs via `eval` with
   `{"__builtins__": {}}` and a namespace containing only scoped model
   classes and whitelisted ORM helpers.
4. **Pre-execution row filters** — scope row filters wrap the queryset
   before any terminal method (`count()`, `aggregate()`, slicing) runs.
5. **Database guardrails** — cost gating, statement timeouts, row caps.
6. **Audit** — every question, block, and expression is logged.

A 150+ entry injection corpus runs in CI; any corpus entry passing
validation fails the build.

## What this package does NOT protect against

- A malicious *developer* with settings access (they already have the DB).
- Prompt content leaking to your chosen LLM provider — use Ollama or a
  self-hosted endpoint if your schema names are sensitive.
- Denial of wallet on paid providers — set throttles (`API_THROTTLE_RATE`)
  and budgets appropriate to your deployment.

## Reporting a vulnerability

If you find a way to make a generated expression mutate data, read fields
outside a scope, or execute anything beyond the ORM allowlist, please email
the maintainer privately (see `pyproject.toml` authors) rather than opening
a public issue. Include the expression and your `ASK_AI` scope config.
You can expect an acknowledgment within 72 hours. Fixes for confirmed
validator escapes are released as fast-tracked patch versions.
