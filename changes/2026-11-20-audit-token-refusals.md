MCP over HTTP now writes an `AskLog` row for calls refused before a user is
known: a missing token, a token issued for another server, or a token whose
subject is not an active user. The row has no user and no scope,
`blocked_stage="auth"`, `error_class="AskScopeError"` and the reason
(`no_token`, `wrong_resource`, `no_user`) in `error_detail`, plus the token's
cleaned `client_id` and `token_subject`. The question is capped at 2,000
characters and the bearer token is never stored. Nothing is written when
`ASK_AI["AUDIT"]` is off, and an audit failure never changes the refusal.
