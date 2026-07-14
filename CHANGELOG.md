# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/) and this project adheres to
[Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-08-08

First public release.

### Added
- `AskMixin` / `AskManager`: `Model.objects.ask()`, `instance.ask_about()`,
  `return_qs=True`, `ask_exclude`, `ask_business`.
- 6-stage pipeline: scope → context → pathfind → translate → validate/execute
  → format, with per-stage traces and one self-repair round.
- Allowlist AST validator with frozen, builtins-free execution namespace and
  a 150+ entry hostile-expression corpus enforced in CI.
- Scopes mapped to Django Groups: schema visibility, field exclusion,
  `aggregates_only` data mode, row-level filters applied pre-execution,
  relations to invisible models stripped from context and allowlists.
- Guardrails: EXPLAIN cost gating (Postgres), row-estimate gating (MySQL),
  statement timeouts, `MAX_ROWS` collapse, aggregate answer cache.
- Providers: Ollama, OpenAI, Anthropic, Gemini, Groq, Mistral, Cohere,
  Together, Azure OpenAI, Bedrock; routing, fallback chain, retries with
  backoff, circuit breaker; entry-point plugin discovery.
- Surfaces: `manage.py ask_ai` REPL/one-shot with `--doctor`, DRF REST API
  with sessions + capabilities, embeddable widget/console template tags,
  `AskAdminMixin` admin panel, Celery-beat scheduled asks with webhooks.
- Audit: `AskLog` for every question (including blocks), hashed prompts by
  default. Ephemeral aggregate cache, route picks, and API sessions live in
  Django cache (`CACHE_ALIAS`) — not package DB tables.
- Intent-aware knowledge: `data` / `knowledge` / `decision` / `structure`;
  pluggable `CONTEXT_PROVIDERS` (LocalDocs + MCP); citations on public answers.
- Certified questions + host metrics library (zero-token replay); learning-first
  suggestion chips; chart payloads; explain-this-record; `ask_eval` harness.
- Phase 3: "Why?" drill-downs (`follow_ups`), data-quality suggestion packs,
  anomaly sentinel (`MetricSnapshot`, `manage.py ask_watch`, `watched` flag).
- Soft cost confirm via `CONFIRM_ABOVE_COST` + `confirm=True`.
- Production temporal path: today/yesterday counts from schema date fields
  (zero-token), auto-inject date filters when the LLM forgets them, and
  user-facing errors that never leak ORM repair recipes.
- Host production playbook: `docs/production.md` (metrics-first, eval, demo script).
- Testing: `mock_llm()` context manager/decorator and
  `DeterministicProvider` for zero-network CI.
- Business context: per-app `ask_context.py` autodiscovery (glossary +
  rules + metrics), `CONTEXT_DOCS` markdown routing, tiered token-budgeted
  context (docs excluded from pure data asks).
- Example project with four demo roles and seeded shop data.
