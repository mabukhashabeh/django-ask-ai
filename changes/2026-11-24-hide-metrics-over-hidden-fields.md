Governed metrics are now filtered by the caller's scope before they are shown.
A metric whose expression names a field excluded by the scope or agent profile,
or whose model is not visible, no longer appears in clarify topics, in the
metrics block of the LLM prompt, or in `GET /ask/capabilities/` suggestions.
New helper: `django_ask_ai.context.metric_visibility.visible_metrics(scope)`.
`render_metrics_block()` and `suggest_overview()` / `suggest_for_models()`
accept an optional `metrics` subset; their defaults are unchanged.
