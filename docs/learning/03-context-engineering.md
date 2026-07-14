# Chapter 3 — Context engineering

"Context engineering" = deciding what the model gets to see, per request.
It replaced "just fine-tune it" as the default answer for most products:
context is instant, auditable, per-user, and free of training pipelines.

## The problem

Your project might have 300 models. Serializing all of them into every
prompt would cost tens of thousands of tokens per question, drown the
signal, and leak schema the asking user shouldn't see. Token cost must
scale with the *question*, not the *project*.

## The tiered solution

This package builds context in tiers (see `context/builder.py`):

- **Tier 0** — one line per model ("shop.Order: a customer's purchase"),
  cached, cheap. Used for orientation and refusal messages.
- **Tier 1** — full field/type/choices/help detail, but only for the
  handful of models the question actually needs.
- **Business layer** — glossary, rules, and doc chunks routed by
  relevance (`context/business.py`).
- **Registries** — URLs/migrations/commands, included only when trigger
  words appear in the question.

## Routing: which models does a question need?

`introspect/router.py` scores lexical overlap between question tokens and
each model's weighted vocabulary (name > fields > choices), boosted by
your glossary ("revenue" → `shop.Order`). It's deterministic, free, and
testable — no LLM in the loop. An embeddings router can slot in behind the
same interface when fuzzier matching is worth a dependency.

This is the same shape as **RAG** (retrieval-augmented generation): store
knowledge outside the model, retrieve the relevant slice per query, put it
in the prompt. Here the "knowledge base" is your `_meta` API and the
retrieval is a lexical scorer — but the architecture is RAG.

## The budget

Sections are added in priority order until `CONTEXT_TOKEN_BUDGET` would
overflow; the rest are dropped and *recorded* (`ContextReport.dropped`).
Never fail a question because a doc chunk didn't fit — degrade in a
controlled, observable order.

## Scope filtering comes first

Context is built from the **scope-filtered** index — an invisible model or
field never reaches the builder at all. Security by construction beats
security by instruction: you cannot leak what was never in the prompt.
