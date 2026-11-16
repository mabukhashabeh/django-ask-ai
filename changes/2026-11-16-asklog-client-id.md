`AskLog` gains two fields, `client_id` and `token_subject` (migration
`0005_asklog_client_id`). MCP calls over HTTP record which OAuth client asked
and the token's subject next to the Django user, so two clients acting for
the same user can be told apart. Values are cleaned and truncated; the bearer
token is never stored. `Pipeline.run` and `call_ask_tool` accept an optional
`audit_context` (`django_ask_ai.audit_context.AuditContext`) for other
token-authenticated surfaces. The stdio tool leaves both fields empty.
