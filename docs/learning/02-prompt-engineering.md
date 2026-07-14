# Chapter 2 — Prompt engineering (for structured work)

Prompting for a *product* is nothing like prompting a chat window. You are
writing a contract, and the model is an unreliable contractor.

## Rule 1: demand a typed output

Free-form text is unusable by code. This package forces every translate
call to return exactly:

```json
{"type": "queryset_expr", "value": "Order.objects.count()", "explanation": "..."}
```

with `type` from a closed enum (`queryset_expr`, `schema_lookup`,
`url_lookup`, `migration_check`, `code_snippet`, `prose_answer`,
`refuse`). See `OUTPUT_TYPES` in `src/django_ask_ai/engine/outputs.py`.
Giving the model a **refuse** type is crucial: without a sanctioned way to
say "I can't", models improvise — and improvisations leak.

## Rule 2: the system prompt is a spec, not a vibe

Read `TRANSLATE_SYSTEM_V1` in `src/django_ask_ai/engine/prompts.py`. Notice
its structure:

- **Identity + boundary** first: "You are a translator, not an executor."
- **Exact output format** with the JSON shape inline.
- **Closed lists** of allowed methods/helpers — mirroring (but never
  replacing!) the validator's allowlists.
- **Behavioral rules**: prefer aggregates, never invent fields, answer in
  the question's language, refuse rather than describe workarounds.

That last rule was added after live testing: a model asked for hidden
emails cheerfully *described how to query them* in prose. The fix was
belt (prompt: "never describe workarounds") *and* suspenders (code: strip
relations to invisible models from context — chapter 4's philosophy).

## Rule 3: expect malformed output; repair once

`parse_typed_output()` handles fenced JSON, bare JSON amid prose, and
outright garbage. On failure the pipeline retries once with a repair
suffix ("Your previous reply was not valid JSON…"). On *validation*
failure it retries once showing the model its own error
(`Pipeline._repair_translate`). One repair round is the sweet spot:
more rounds cost tokens and rarely converge.

## Rule 4: version your prompts

Prompts are code. `PROMPT_VERSION` is logged with every audit row, so when
you improve a prompt you can A/B the block-rate before/after in `AskLog`.

## Rule 5: two calls beat one

This package makes *two* LLM calls per data question:

1. **translate** — schema context in, tiny JSON out. Precision matters.
2. **format** — question + result payload in, friendly prose out.

Splitting them means each prompt does one job well, the formatting model
never sees the schema, the translate model never sees row data, and you
can route each to a different backend (fast local for format, careful for
translate).
