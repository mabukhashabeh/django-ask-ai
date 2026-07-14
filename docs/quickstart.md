# Quickstart

## 1. Install

```console
pip install django-ask-ai
```

The only hard dependency is Django. For the REST API add
`django-ask-ai[drf]`; for scheduled asks add `[celery]`.

## 2. Pick a backend

The default path is a free local model via [Ollama](https://ollama.com):

```console
ollama pull llama3.1
```

```python
# settings.py
INSTALLED_APPS = [..., "django_ask_ai"]

ASK_AI = {
    "BACKENDS": {
        "default": {
            "PROVIDER": "ollama",
            "MODEL": "llama3.1",
            "BASE_URL": "http://localhost:11434",
        },
    },
}
```

Cloud instead? Swap the backend:

```python
"default": {
    "PROVIDER": "openai",       # or anthropic, gemini, groq, mistral, ...
    "MODEL": "gpt-4o-mini",
    "API_KEY": os.environ["OPENAI_API_KEY"],
},
```

## 3. Migrate and sanity-check

```console
python manage.py migrate
python manage.py ask_ai --doctor
```

`--doctor` verifies your settings, pings each backend, prints the schema
index, governed metrics, and whether any certified questions have drifted
after a migration.

Teach product vocabulary with `yourapp/ask_context.py` (glossary, rules,
**metrics** — see [business context](business-context.md)). Evaluate accuracy
on your own schema:

```console
python manage.py ask_eval path/to/suite.json
```

## 4. Mix in and ask

```python
from django_ask_ai import AskMixin

class Order(AskMixin, models.Model):
    """A customer's purchase."""            # docstrings feed the LLM context
    status = models.CharField(max_length=16, choices=STATUS)
    total = models.DecimalField(max_digits=10, decimal_places=2)
    internal_margin = models.DecimalField(max_digits=6, decimal_places=2)

    ask_exclude = ["internal_margin"]        # never shown to the LLM
    ask_business = "An order is 'stuck' if paid >48h with no shipment."
```

```pycon
>>> Order.objects.ask("how many orders were paid this week?").answer
'There were 12 paid orders this week.'

>>> result = Order.objects.ask("orders from Jordan", return_qs=True)
>>> result.queryset          # validated lazy queryset — use it in your view
```

Or from the terminal:

```console
python manage.py ask_ai                 # interactive REPL
python manage.py ask_ai "how many customers signed up this month?" --json
python manage.py ask_ai "..." --show-qs # also print the generated queryset
```

## 5. Next steps

- [Grant scoped access to non-developers](scopes.md)
- [Embed the widget or API in your product](surfaces.md)
- [Teach it your business vocabulary](business-context.md)
