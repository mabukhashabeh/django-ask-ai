# API reference

Everything importable from `django_ask_ai` directly is public and covered
by SemVer. Anything reached via a submodule path is internal and may change
between minor versions.

```python
from django_ask_ai import (
    AskMixin, AskManager, AskQuerySet,   # model integration
    ask, ask_explain, ask_fix,           # functions
    mock_llm, DeterministicProvider,     # testing
    __version__,
)
```

---

## `ask(question, **kwargs) -> AskResult`

Module-level entry point; runs the full pipeline without a model anchor
(the router picks relevant models from the question).

```python
from django_ask_ai import ask

result = ask("how many orders were paid this month?", user=request.user)
print(result.answer)
```

Keyword arguments:

| Argument | Type | Default | Meaning |
|---|---|---|---|
| `user` | `User \| None` | `None` | Resolves the scope from the user's Groups; also row-filter input |
| `scope` | `str \| None` | `None` | Force a named scope (must be permitted for `user`) |
| `model` | `type \| None` | `None` | Anchor the question to one model |
| `instance` | `Model \| None` | `None` | Anchor to a single record (`ask_about`) |
| `return_qs` | `bool` | `False` | Also return the lazy queryset on `result.queryset` |
| `agent_profile` | `str \| None` | `None` | Narrow the call to an `ASK_AI["AGENT_PROFILES"]` entry (never widens; see [Scopes](scopes.md#agent-profiles-less-than-the-user-opt-in)) |

Raises subclasses of `AskError` only when the pipeline cannot run at all
(misconfiguration). Question-level failures — blocked expressions, provider
outages — are reported on the result (`blocked`, `answer`), not raised, so
surfaces never 500 on a bad question.

---

## `AskResult`

Returned by every ask. Fields:

| Field | Type | Meaning |
|---|---|---|
| `answer` | `str \| None` | Final natural-language answer |
| `output_type` | `str` | `queryset_expr`, `schema_lookup`, `url_lookup`, `migration_check`, `code_snippet`, `prose_answer`, or `refuse` |
| `generated_expression` | `str` | The validated ORM expression (empty for non-data answers) |
| `explanation` | `str` | The model's one-line rationale |
| `queryset` | `QuerySet \| None` | Lazy queryset when `return_qs=True` |
| `payload` | `Any` | Raw serialized result (rows/aggregate) before formatting |
| `blocked` | `bool` | True if a guard stopped the question |
| `blocked_stage` | `str` | Which stage blocked (`validate`, `guardrails`, `scope`, …) |
| `cached` | `bool` | Answer served from the Django cache (`CACHE_ALIAS`) |
| `intent` | `str` | `data` \| `knowledge` \| `decision` \| `structure` |
| `citations` | `list` | KB sources when knowledge/decision used docs/MCP |
| `follow_ups` | `list[str]` | Zero-token "Why?" drill-down suggestions |
| `needs_confirmation` | `bool` | Soft cost gate — re-ask with `confirm=True` |
| `certified` / `library_source` | | Certified / metric / breakdown / structure replay |
| `tokens_in` / `tokens_out` | `int` | Total LLM tokens for this ask |
| `cost_estimate` | `float` | Estimated cost in USD (0 for local providers) |
| `duration_ms` | `int` | Wall-clock total |
| `traces` | `list[StageTrace]` | Per-stage name/duration/ok for debugging |
| `audit_id` | `int \| None` | PK of the `AskLog` row |
| `scope` | `str` | Scope name the question ran under |
| `receipt` | `AnswerReceipt \| None` | What the query behind a data answer counted (see below); `None` for blocked, cached and non-data answers |

`result.to_public_dict()` returns the sanitized envelope used by the API
and widget (no expressions, no traces) — use it when passing results to
end users.

### Answer receipt

A data answer can be wrong without any error: the model takes one reading
of an ambiguous question ("orders" meaning paid orders only, or this month
only) and returns a confident number. `result.receipt` shows the reading
that was taken, so the person asking can check it.

The receipt is built from the validated ORM expression with Python's `ast`
module. It never repeats the model's explanation, so it cannot list a
filter the query does not contain.

| Field | Meaning |
|---|---|
| `model` | Root model, e.g. `Order` |
| `filters` | Every condition, e.g. `status = 'paid'`, `NOT status = 'cancelled'`, `created_at >= timezone.now() - timedelta(days=30)` |
| `period` | The subset of `filters` about time (date parts, `timezone`, `timedelta`, …) |
| `grouping` / `fields` | `values()` fields before `annotate()` (grouping) or returned as columns |
| `aggregation` | `count()`, `n = Count('id')`, `t = Sum('total')`, … |
| `ordering` / `limit` / `modifiers` | `order_by()` fields, a slice such as `first 5`, `distinct` |
| `scope` / `row_filter` | Scope name, and whether its row filter narrowed the rows |
| `row_count` | Rows returned or matched (`None` for a single value) |
| `source` | `generated`, or the library that answered (`certified`, `metric`, …) |
| `assumptions` | Steps the pipeline added, e.g. a date filter for "today", or "more than MAX_ROWS rows matched; the answer shows the count only" |

`to_public_dict()` includes it as `receipt` (lists instead of tuples).
The scope's row filter itself is never shown, only that one applied.
When auditing is on, the same dictionary is stored in `AskLog.receipt`
(migration `0007_asklog_receipt`), so the audit log records what each
answer counted, not only the expression that ran.

---

## `AskMixin`

Abstract model mixin adding the ask surface to a model.

```python
class Order(AskMixin, models.Model):
    ...
    ask_exclude = ["internal_margin"]           # never shown to the LLM
    ask_business = "An order is a paid cart."   # extra Tier1 context
```

- `Order.objects.ask(question, *, user=None, scope=None, return_qs=False)`
  — anchored ask; the model is guaranteed to be in context.
- `instance.ask_about(question, *, user=None, scope=None)` — single-record
  ask; the instance is serialized PII-stripped into context, without
  relations to models the user's scope cannot see. A record outside the
  scope's `row_filter` or `OBJECT_PERMISSIONS` filter is not rendered.

`AskManager` / `AskQuerySet` are exported for composing with existing
custom managers (`AskManager.from_queryset(MyQuerySet)` style).

---

## `ask_explain(queryset) -> str`

Prose explanation of an existing queryset, from its compiled SQL. One LLM
call, display-only.

```python
ask_explain(Order.objects.filter(status="paid").select_related("customer"))
# "Fetches paid orders together with their customer rows in one query…"
```

## `ask_fix(queryset, context="") -> str`

Performance/correctness review of a queryset. Suggestions are text —
nothing returned is ever executed.

---

## Testing utilities

### `mock_llm(returns)`

Context manager that replaces every provider with canned responses.
`returns` is a string, a dict (JSON-encoded for you), or a list for
multi-call sequences (translate, then format):

```python
from django_ask_ai import mock_llm

def test_order_count(db):
    with mock_llm([
        {"type": "queryset_expr", "value": "Order.objects.count()", "explanation": "count"},
        "You have 3 orders.",
    ]):
        result = Order.objects.ask("how many orders?")
    assert result.answer == "You have 3 orders."
```

The yielded provider records `seen_prompts` (list of `(system, user)`
tuples) for asserting on what the model was shown.
`django_ask_ai.testing.mock_llm_decorator` is the decorator form.

### `DeterministicProvider`

A registered provider (`"deterministic"`) returning `responses` in order.
Point `ASK_AI["BACKENDS"]` at it for full-stack tests through real
settings, no network.

---

## Exceptions

All inherit `django_ask_ai.exceptions.AskError`:

`AskConfigError`, `AskScopeError`, `AskValidationError`,
`AskGuardrailError`, `AskProviderError`, `AskExecutionError`.
Each carries a `hint` attribute with a suggested fix; surfaces render the
message only, never internals.

---

## Settings

The full `ASK_AI` settings schema, with defaults and validation rules, is
documented in [quickstart](quickstart.md) and enforced at startup by
`django_ask_ai.conf` — a typo'd key fails fast with a nearest-key
suggestion.
