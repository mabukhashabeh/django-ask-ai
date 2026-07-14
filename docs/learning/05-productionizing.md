# Chapter 5 — Productionizing LLM features

The demo is the easy 20%. This chapter covers the 80% that makes an LLM
feature shippable, each pattern pointing at its implementation here.

## Providers fail — plan for it

LLM APIs rate-limit, time out, and have outages measured in hours.
`providers/router.py` implements the standard trio:

- **Retries** with exponential backoff + jitter, only on retryable errors
  (429/5xx/timeouts — never on a 401).
- **Fallback chains** per task: `"translate": ["ollama", "openai"]` — if
  the local model is down, the question still gets answered.
- **Circuit breaker**: after N consecutive failures a provider is skipped
  for a cool-down window, so a dead API doesn't add 30s of timeouts to
  every request.

## Route tasks to models, not one model to everything

Translation needs care; formatting a result into a sentence doesn't.
`ASK_AI["TASK_ROUTING"]` lets you send `translate` to a strong model and
`format` to a cheap/local one. This is often a 5–10× cost saving.

## Cache aggressively — but scope the key

`engine/guardrails.py` caches answers keyed on
`(question, scope, schema_hash)`. Scope in the key prevents one user's
answer leaking to a user with different permissions; the schema hash
auto-invalidates on migration (`apps.py` hooks `post_migrate`).

## Audit everything

`AskLog` records who asked what, the generated expression, validation
outcome, per-stage timings, tokens in/out, provider used, and error class.
This is simultaneously your security audit trail, your cost dashboard, and
your eval dataset — real questions with real outcomes are exactly what you
need to test prompt changes against.

## Test without the network

CI must be deterministic and free. `testing.mock_llm()` patches the
provider layer with canned typed outputs; `DeterministicProvider` maps
question patterns to responses for end-to-end tests. The security corpus
needs no LLM at all — it feeds expressions straight to the validator.
460 tests run with zero API calls.

## Watch the economics

Every response carries `tokens_in`/`tokens_out`. Sum them per scope, per
day, in `AskLog`. The context budget (chapter 3) is what keeps that curve
flat as your project grows — cost scales with the question, not the
schema.

## Where to go next

- Swap the lexical router for embeddings and measure routing accuracy.
- Build an eval set from your `AskLog` and score prompt versions.
- Read the pipeline top to bottom (`engine/pipeline.py`) — it is the
  whole architecture in one file: resolve scope → build context →
  translate → validate → execute → format, with audit around it all.
