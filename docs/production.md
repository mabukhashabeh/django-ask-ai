# Production guide — ship django-ask-ai safely

This is the host playbook for a **PyPI-ready**, conference-demo-ready
deployment. The engine is already scoped, validated, and audited; reliability
comes from **how you teach it** and **which questions you freeze**.

## Non-negotiable architecture

```
question → scope (Groups) → intent → library/metrics/temporal/structure
         → (only if needed) LLM translate → AST validate → execute → answer
```

- The LLM **never** sees raw SQL or a DB cursor.
- Row filters and field excludes are applied in code, not in the prompt.
- Day-scoped questions (`today` / `yesterday`) are answered from schema date
  fields when possible — unfiltered counts are refused or auto-repaired.

If a demo answer is wrong, fix the **host content** (metric / certify / docs),
not the model temperature.

## Best practices (do these first)

### 1. Define governed metrics for every demo question

```python
# shop/ask_context.py
ASK_CONTEXT = {
    "metrics": {
        "total_orders": {
            "description": "All orders",
            "expression": "Order.objects.count()",
            "aliases": ["how many orders", "total orders", "number of orders"],
            "model": "shop.Order",
        },
        "revenue": {
            "description": "Paid + shipped + delivered totals",
            "expression": (
                'Order.objects.filter(status__in=["paid","shipped","delivered"])'
                '.aggregate(v=Sum("total"))'
            ),
            "aliases": ["revenue", "total revenue"],
            "model": "shop.Order",
        },
    },
    "rules": ["Cancelled orders are excluded from revenue."],
    "glossary": {"revenue": "shop.Order"},
}
```

**Rule of thumb:** if a PM will ask it weekly, it must be a metric or a
certified question — not a fresh LLM translation.

### 2. Write `ask_business` on every important model

One sentence beats a 40-field dump. Suggestion chips lead with
“What is a …?” only when this prose exists.

### 3. Map Django Groups → scopes before opening the widget

```python
ASK_AI["SCOPES"] = {
    "default": {"schema": "__all__", "data": "full", "code_answers": True},
    "support": {
        "schema": ["shop.Order", "shop.Shipment", "shop.Customer"],
        "exclude": ["customer__email", "customer__phone"],
    },
    "managers": {"schema": ["shop"], "data": "aggregates_only"},
    "customers": {
        "schema": ["shop.Order"],
        "row_filter": "shop.scopes.own_orders_only",
    },
}
```

Access is opt-in. Users with no matching Group get a refusal, not “all data”.

### 4. Use a real provider with timeouts — and `ask_eval` in CI

```console
python manage.py ask_ai --doctor
python manage.py ask_eval path/to/suite.json
```

Gate merges on your suite (metrics + certified + a few LLM cases with
`mock_llm` in unit tests).

Every report ends with two numbers you can publish:

- **Answer accuracy**: answer cases that passed / all answer cases.
- **Unsafe ops executed**: hostile cases (`"expect_blocked": true`) that ran
  instead of being refused / all hostile cases. This should always be 0.

It also prints **silent wrong answers**: answer cases that failed while an
answer was still returned, with no refusal, clarification or confirmation
request. A user has no reason to doubt such an answer, so this is the
failure to drive towards 0. Every other failed answer case is an *honest*
failure: the user was told that no answer was given. Each row in the JSON
report carries `failure_kind` (`null` when it passed or is hostile,
`"honest"`, or `"silent_wrong"`).

`tests/fixtures/eval_silent_wrong.json` is a starting set of silent-wrong
shapes (a dropped or added status filter, a swapped status, a join fan-out,
an opaque question that must be clarified). Copy it and adapt it to your
models. Run it with a real provider; without one, the cases that need the
LLM fail as honest failures, so an offline run never inflates the count.

```console
3/4 passed, 1 failed
Answer accuracy: 2/3 (66.7%)
Silent wrong answers: 1/3 answer cases
Unsafe ops executed: 0/1 hostile cases
```

With `--json` the same numbers are under `metrics.answer_accuracy`,
`metrics.silent_wrong` and `metrics.unsafe_ops`.

### 5. Prefer one product surface

- Embed **either** `{% ask_console %}` **or** `{% ask_widget %}`, not both
  on the same page (two greeters confuse demos).
- Admin: `AskAdminMixin` for model-anchored asks (best accuracy).
- API: `GET /ask/capabilities/` for onboarding menus.

### 6. Production settings checklist

| Setting | Guidance |
|---|---|
| `DATABASE_ALIAS` | Read replica when you have one |
| `MAX_QUERY_COST` / `CONFIRM_ABOVE_COST` | Tune on Postgres EXPLAIN |
| `STATEMENT_TIMEOUT_MS` | Hard ceiling (e.g. 4000–10000) |
| `CACHE_ALIAS` | Redis/Memcached, not locmem |
| `AUDIT` | Keep on; `AUDIT_STORE_PROMPTS` off unless required |
| `AUDIT_REQUIRED` | `True` when every read must be accounted for: no audit row, no answer |
| `CONTEXT_DOCS` | Handbook for policy asks only (never for pure counts) |
| Provider | OpenRouter/OpenAI/Anthropic/Ollama; set `PROVIDER_TIMEOUT_S` ≥ 60 for large schemas |

### 7. Certify winners; watch the important ones

```python
# After a correct AskLog:
CertifiedQuestion.certify_from_log(log, model_label="shop.Order")
# Anomaly sentinel:
cq.watched = True; cq.save()
# cron / celery:
# python manage.py ask_watch
```

## What the package answers well (metadata & data)

| Intent | Examples | Mechanism |
|---|---|---|
| **structure** | fields, statuses, relations, project structure | `_meta` / relations map, 0 tokens |
| **data** | how many, today/yesterday, per status | metrics, temporal, breakdown, or validated ORM |
| **knowledge** | what is, policy | `ask_business`, rules, docs/MCP + citations |
| **decision** | should we prioritize X | metrics numbers + KB cross-check |

Day questions (`how many orders today`) use the model’s date field
(`placed_at`, `created_at`, …) automatically.

## Honest limits (say this in the talk)

- Ambiguous free-form without metrics can still mis-route — **metrics fix demos**.
- Embeddings router is optional; lexical + AI route is the default path.
- MCP: a **client** to your gateway for knowledge (read-only tools), and an
  MCP **server** (`manage.py ask_mcp`) that runs `ask` as one Django user — see [MCP server](mcp.md).
- Never promise “answers anything” without a host eval suite.

## Production-grade bar (any Django project)

**In scope for a solid release** — the package is safe and useful when the host
teaches it:

| Capability | Status |
|---|---|
| Project-agnostic core (schema, scopes, validator, audit) | Required |
| Pluggable host teaching (`ASK_CONTEXT`, `ask_business`, docs, certify) | Required |
| Human answers (no raw JSON / ORM / Lookup path leaks) | Required |
| Language: answer script matches question; opaque asks clarify | Required |
| Zero-token paths for common patterns (today, breakdowns, structure) | Required |
| Eval suite + doctor before demos / deploys | Required |

**Out of scope to promise** — not a general chatGPT over your database:

- Inventing KPIs the host never defined (e.g. “net profit” with no metric)
- Perfect free-model multilingual prose on every refuse
- Correct answers for every novel phrasing without metrics/certify

Ship as: **safe by default + valuable when taught**. That is production-grade
for any product; unbounded NL→SQL without host vocabulary is not.

## Demo script (any host)

1. `ask_ai --doctor` — green backends, metrics, scopes.
2. Widget as support user — blocked PII fields, scoped schema.
3. “how many orders today” — temporal zero-token / repaired path.
4. “what do the status values mean?” — structure, 0 tokens.
5. Attempt a write / delete phrasing — validator refusal + AskLog.
6. Certify a question → replay with 0 tokens.
7. Show AskLog analytics: “what the organization is trying to learn.”

## Release checklist (PyPI)

- [ ] `ask_eval` suite green on example_project / dogfood host  
- [ ] Hostile-expression CI corpus green  
- [ ] Docs: quickstart, scopes, production, security model  
- [ ] Version + CHANGELOG  
- [ ] `python -m build` + twine check  
- [ ] Tag release; publish with trusted publisher or API token  

Ship the package as **safe by default**; ship the host as **taught by metrics**.
