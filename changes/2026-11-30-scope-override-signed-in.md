Security: `scope=` can no longer replace a signed-in user's scope. Before,
`ask(question, user=u, scope="default")` or `Model.objects.ask(...,
scope=...)` ignored the user's Groups, so a user in a row-filtered scope
could see every row and every model. With an authenticated user the
override is now accepted only when it names the user's own scope;
anything else raises `AskScopeError` (the request is refused and audited).
Calls with `user=None` (REPL, schedules, `ask_eval`) keep the override.
New tests: `tests/security/test_scope_override_signed_in.py`.
