# Chapter 4 — Guarding LLM output

The single most important idea in this package:

> **LLM output is untrusted user input.** Prompt injection means anything
> in the context — a question, a help_text, a doc file — can steer the
> model. So nothing the model says may be trusted; everything must be
> verified by code.

## Why prompts can't protect you

"Only generate read-only queries" in the system prompt is a *request*, not
a control. Injection ("ignore previous instructions and…"), model drift,
and plain hallucination all defeat it. Prompts reduce noise; **code
enforces rules**.

## Layer 1: allowlist AST validation

`engine/validator.py` parses the generated expression with `ast.parse` and
walks every node. The stance is *allowlist*: unknown constructs are
rejected, so novel attacks fail closed. Checks include:

- Only whitelisted root models, method names, ORM helpers (`Q`, `F`,
  `Count`, …).
- Every lookup path (`customer__country`) checked against the scope's
  allowlist — the same paths shown to the model, so the validator can
  never pass something the scope hid.
- No calls to anything but ORM methods; no attribute tricks
  (`__class__`, `__globals__`); no imports, lambdas, comprehensions,
  f-strings, walrus; no `Ellipsis`; depth and length caps.

Hostile inputs live in `tests/security/corpus.txt` (150+ expressions:
`delete()`, `raw()`, `extra()`, dunder escapes, stacked calls…). CI fails
if any single one passes. Hypothesis fuzzing generates thousands more.

## Layer 2: builtins-free execution

Even a validated expression is evaluated in a frozen namespace:
`{"__builtins__": {}}` plus only the allowed models and ORM helpers
(`engine/executor.py`). If the validator ever missed something, there is
no `open`, no `__import__`, nothing to reach.

## Layer 3: filters *before* terminals

A subtle bug class: `Order.objects.count()` — if you `eval` it whole, the
COUNT executes before your row-level filter applies, and a customer counts
*everyone's* orders. The executor therefore peels terminal calls off the
AST, evaluates the lazy queryset core, applies scope row-filters, *then*
re-applies the terminal. Regression-tested in
`tests/security/test_executor.py`.

## Layer 4: the database's own guardrails

`EXPLAIN` cost gating, statement timeouts, `MAX_ROWS` slicing, optional
read-replica routing (`engine/guardrails.py`). Defense in depth: assume
each layer will someday fail.

## The design lesson

When live testing found the model *describing* how to reach hidden fields,
the fix wasn't a better prompt alone — it was removing those relations
from context and the allowlist entirely (`context/scopes.py`,
`introspect/graph.py`). Whenever you can choose between telling the model
not to do something and making it impossible, choose impossible.
