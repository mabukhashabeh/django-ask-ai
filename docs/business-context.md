# Business context — teach it your vocabulary

Schema alone answers "how many orders". Business context answers "how much
revenue did we lose to churn last quarter". Four layers feed the model, all
merged automatically:

## 1. Model metadata (free — you already have it)

Docstrings, `verbose_name`, `help_text`, and `choices` all flow into the
context. Writing good `help_text` now literally makes your project smarter.

"What statuses exist?" is answered from `choices`, not from the rows. If the
model writes a query that only lists the options (`values("status")`, or
`filter(status__in=[...every choice...])`), the answer comes from the field's
`choices` instead. A query that counts, sums, groups or narrows to some of
the values, such as `filter(status__in=["paid", "shipped"]).aggregate(...)`
or `values("status").annotate(n=Count("id"))`, is a data question and runs.

## 2. Per-model notes

```python
class Order(AskMixin, models.Model):
    ask_business = (
        "Revenue = paid + shipped + delivered orders. "
        "An order is 'stuck' if paid >48h with no shipment."
    )
```

## 3. Per-app `ask_context.py` (autodiscovered)

```python
# shop/ask_context.py
ASK_CONTEXT = {
    "glossary": {
        "revenue": "shop.Order",      # term -> model that answers it
        "client": "customer",         # synonym -> field/term
    },
    "rules": [
        "The fiscal year starts in April.",
        "Cancelled orders are excluded from revenue.",
    ],
    # Governed metrics — preferred for advanced product questions.
    # Matched aliases replay the frozen expression with ZERO LLM tokens.
    "metrics": {
        "revenue": {
            "description": "Sum of paid + shipped + delivered order totals",
            "expression": (
                'Order.objects.filter(status__in=["paid", "shipped", "delivered"])'
                '.aggregate(v=Sum("total"))'
            ),
            "aliases": ["revenue", "sales", "إيرادات"],
            # optional: scope this metric to one model so its suggestion chip
            # only appears on that model's admin page. Omit and the package
            # infers the owner from the expression (Order.objects → Order).
            "model": "shop.Order",
        },
    },
}
```

The glossary also powers the *router*: "total revenue this month" routes to
`shop.Order` even though no word overlaps the model name.

**Metrics are the accuracy lever for product questions.** Define a metric once;
every matching ask (any language alias) replays the validated expression
without calling the LLM. Certify ad-hoc successful asks from the AskLog admin
action to grow the same library from real usage.

**Metrics follow the caller's scope.** A metric is listed to a caller (clarify
topics, the metrics block in the LLM prompt, `GET /ask/capabilities/`
suggestions) only when they could run it: its model is visible to them and
its expression names no field their scope or agent profile excludes. With
`"exclude": ["total"]`, a `revenue` metric over `Sum("total")` is neither
offered nor described to that caller; `total_orders` still is. Running it was
already refused by the validator; this keeps its name and description from
telling the caller that the hidden figure exists.

## Helping non-technical users discover the project

The admin panel advertises **learning-first suggestion chips** for the model
whose page you are on — so someone who has never seen the schema can start
understanding it before typing anything. They are built deterministically
(no LLM) and scoped to that model:

1. **"What is a &lt;model&gt;?"** — shown when the model has an
   `ask_business` note or a hand-written docstring. Answered from that prose,
   not a field dump. Give every important model a one-line `ask_business` and
   this becomes a real, plain-language definition.
2. **"What do the &lt;status&gt; values mean on &lt;model&gt;?"** — one per
   `choices` field, answered from the choice labels (in any language).
3. **This model's certified questions and governed metrics** — only the ones
   that belong to this model (by the metric's `model` key or its expression),
   so the Company page never shows Order metrics.
4. **Counts / "created today" / per-choice breakdowns** — the query-shaped
   questions, offered *after* the learning ones.

The project-wide `GET /ask/capabilities/` endpoint returns the broader
"what can this project answer?" menu (a sample per model plus the metrics
the caller may see and the certified-question catalogue) for building your own onboarding UI.

The single biggest lever for non-technical discovery is host content: rich
`ask_business` lines, a glossary, `rules`, metrics with **human** descriptions,
and a few certified questions. The package supplies the mechanism; your
`ask_context.py` supplies the language.

## 4. Documentation files

```python
ASK_AI["CONTEXT_DOCS"] = [BASE_DIR / "docs" / "business.md"]
```

Markdown files are split by heading into chunks; only the 3 most relevant
chunks for a given question are included, so a large handbook costs almost
nothing per question.

## 5. Intent-aware knowledge (Jira / Confluence / MCP)

Not every question should hit the business KB. The pipeline classifies intent
first:

| Intent | Examples | KB / Jira |
|--------|----------|-----------|
| `data` | how many, count, top N | **never** — ORM / metrics only |
| `knowledge` | what is, policy, process | yes — docs + MCP, with citations |
| `decision` | should we, prioritize | yes — numbers **and** KB cross-check |
| `structure` | what fields, choices | schema metadata only |

Configure pluggable providers (package-agnostic — no Atlassian hardcoding):

```python
ASK_AI["CONTEXT_PROVIDERS"] = [
    # LocalDocs is auto-added when CONTEXT_DOCS is set.
    {
        "PROVIDER": "django_ask_ai.context.providers.mcp.McpContextProvider",
        "OPTIONS": {
            "url": "http://localhost:8080/mcp",  # your host gateway
            "tool": "jira_search",
            "allowed_tools": ["jira_search", "confluence_search"],  # read-only
            "timeout_s": 8,
            "max_snippets": 3,
            "name": "jira",
        },
    },
]
ASK_AI["KNOWLEDGE_MAX_SNIPPETS"] = 5
```

Write-shaped tool names (`create`, `update`, `delete`, …) are always blocked.
Answers that used the KB include a `Sources:` footer and `citations` on
`result.to_public_dict()`.

## "Why?" drill-downs & data-quality packs

After an aggregate answer, `result.follow_ups` (and `to_public_dict()`)
lists zero-token next questions — breakdown by each `choices` field and by
month on date fields. Admin suggestion chips also include a data-quality
pack (nullable FKs, duplicate identity fields, stale dates) derived from
`_meta` only.

## Anomaly sentinel

Mark a `CertifiedQuestion` as `watched=True` (admin action or code). Then:

```console
$ python manage.py ask_watch          # snapshot + detect
$ python manage.py ask_watch --narrate
```

Or schedule via Celery:

```python
ASK_AI["SCHEDULES"] = [
    {"name": "anomaly-watch", "type": "anomaly", "cron": "0 * * * *",
     "webhook": "https://hooks.slack.com/..."},
]
```

Detection is pure math (z-score / percent-change). The LLM only narrates
when `--narrate` is set and a threshold trips.

## Token discipline

All context passes through the budgeter ([guardrails](guardrails.md)) in
priority order: matched schemas → glossary/rules → registries → doc chunks.
**Doc chunks are not injected into pure `data` asks** — they flow through
intent-gated knowledge providers only. You can verify what was included and
dropped per question via `result.traces` / `ContextReport` in code.
