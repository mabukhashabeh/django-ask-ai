New security test `tests/security/test_entry_point_coverage.py` checks all
entry points together. An AST scan lists every call into the engine and
fails when an unlisted one appears; user-bound surfaces must pass the
caller's user and operator surfaces (REPL, `ask_eval`, schedules, anomaly
snapshots) must pass `user=None` literally. The same row-filter,
hidden-model and payload-widening scenarios run through `ask()`,
`Model.objects.ask()`, the widget view, the DRF API, the admin panel and
MCP over stdio and HTTP, and the record surfaces refuse a record outside
the user's rows. No runtime behaviour changes. `docs/security-model.md`
gains an "Entry points" table.
