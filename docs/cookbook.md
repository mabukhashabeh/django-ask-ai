# Cookbook

## Free local setup (no API keys, no data leaves the machine)

```console
ollama pull llama3.1
cd example_project
unset ASK_AI_PROVIDER ASK_AI_API_KEY ASK_AI_BASE_URL OPENROUTER_API_KEY
python manage.py migrate && python manage.py seed_demo
python manage.py ask_ai --doctor   # expect: ollama ok
```

```python
ASK_AI = {"BACKENDS": {"default": {
    "PROVIDER": "ollama", "MODEL": "llama3.1",
    "BASE_URL": "http://localhost:11434",
}}}
```

Stage talk script: see `example_project/OFFLINE_DEMO.md`.
Group mapping cookbook: see [scopes.md](scopes.md).

## Cheap local translate + smart cloud analysis

```python
ASK_AI = {
    "BACKENDS": {
        "default": {"PROVIDER": "ollama", "MODEL": "llama3.1",
                    "BASE_URL": "http://localhost:11434"},
        "smart": {"PROVIDER": "anthropic", "MODEL": "claude-sonnet-4-5",
                  "API_KEY": os.environ["ANTHROPIC_API_KEY"]},
    },
    "ROUTING": {"analysis": "smart"},
    "FALLBACK_CHAIN": ["smart"],
}
```

## Run asks against a read replica

```python
ASK_AI["DATABASE_ALIAS"] = "replica"
```

## A "help me" box for end customers

```python
ASK_AI["SCOPES"]["customers"] = {
    "schema": ["shop.Order", "shop.Shipment"],
    "row_filter": "shop.scopes.own_orders_only",
}
```

```django
{% ask_widget greeting="Ask about your orders…" %}
```

Customers ask "where is my order?" and get an answer computed from *their*
rows only.

## Ask about one record in a support tool

```python
order = Order.objects.get(pk=order_id)
result = order.ask_about("why hasn't this shipped yet?", user=request.user)
```

## Deterministic tests for your ask-features

```python
from django_ask_ai import mock_llm

def test_stuck_orders_widget(client, db, support_user):
    client.force_login(support_user)
    with mock_llm(returns=[
        {"type": "queryset_expr", "value": "Order.objects.filter(status='paid').count()"},
        "There are 3 stuck orders.",
    ]):
        response = client.post("/ask/widget/", {"question": "stuck orders?"})
    assert response.json()["answer"] == "There are 3 stuck orders."
```

## Morning metrics in Slack

```python
ASK_AI["SCHEDULES"] = [{
    "name": "morning-numbers",
    "question": "revenue yesterday, orders placed, and any stuck orders?",
    "scope": "managers",
    "cron": "0 8 * * 1-5",
    "webhook": os.environ["SLACK_WEBHOOK"],
}]
```

## Auditing usage and cost

Everything is in Django admin under **Ask AI → ask logs**: filter by scope,
surface, blocked; token counts and durations per question. For programmatic
dashboards, query `django_ask_ai.models.AskLog` like any model.

## Which model should I use?

For translate (question → ORM), instruction-following small models work
well: `llama3.1:8b`, `qwen2.5:14b`, `gpt-4o-mini`, `claude-haiku`. For
format, almost anything. For `ask_explain`/`ask_fix`, use your strongest
model. Measure with your own questions — `AskLog` records everything you
need to compare.
