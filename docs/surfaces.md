# Surfaces — every way to ask

All surfaces run the same pipeline; the differences are auth and packaging.

## Python

```python
Order.objects.ask("how many pending orders?")
Order.objects.ask("orders from Jordan", return_qs=True).queryset
order.ask_about("why hasn't this shipped?")

from django_ask_ai import ask, ask_explain, ask_fix
ask("which app has the most models?")
ask_explain(queryset)     # prose explanation of a queryset's SQL
ask_fix(queryset)         # display-only improvement suggestions
```

## REPL / one-shot

```console
python manage.py ask_ai                          # interactive REPL
python manage.py ask_ai "question" --json        # one-shot for scripts
python manage.py ask_ai "question" --show-qs     # print generated queryset
python manage.py ask_ai --doctor                 # health check
python manage.py ask_ai --rediscover             # rebuild schema caches
```

REPL commands: `models`, `scope <name>`, `--show-qs`, `help`, `exit`.
Exit codes: `0` ok, `3` blocked, `4` provider failure — scriptable in CI.

## REST API (DRF, optional)

```python
path("ask/", include("django_ask_ai.surfaces.urls")),
```

- `POST /ask/` `{"question": "...", "session_id": "..."}` →
  `{"answer", "output_type", "blocked", "session_id", "table"?}`
  Sessions give follow-up questions memory (last 6 turns, per user).
- `GET /ask/capabilities/` → the caller's scope, visible topics, and
  suggested questions — perfect for building your own UI.
- Per-user throttling via `ASK_AI["API_THROTTLE_RATE"]` (default `30/min`).
- Scope always comes from `request.user`; payloads cannot override it.

## Widget & console (no DRF needed)

```django
{% load ask_ai %}
{% ask_console %}                       {# full-width chat #}
{% ask_widget greeting="Need help?" %}  {# compact widget #}
```

Vanilla JS + CSS, self-hosted, CSRF-protected, dark-mode aware, no inline
handlers (CSP-safe). `POST /ask/widget/` works with plain Django.

## Admin panel

```python
from django_ask_ai import AskAdminMixin   # or django_ask_ai.admin

@admin.register(Order)
class OrderAdmin(AskAdminMixin, admin.ModelAdmin): ...
```

Changelist gets an "Ask AI" box scoped to that model; the change form's box
also knows the specific record (`ask_about` semantics). Respects
`has_view_permission`.

## Scheduled asks (Celery, optional)

```python
ASK_AI["SCHEDULES"] = [{
    "name": "daily-ops",
    "question": "how many orders were placed yesterday and how many are stuck?",
    "scope": "managers",
    "cron": "0 8 * * *",
    "webhook": "https://hooks.slack.com/services/...",
}]

# celery.py
from django_ask_ai.surfaces.schedules import build_beat_schedule
app.conf.beat_schedule.update(build_beat_schedule())
```

Your project reports to Slack every morning.
