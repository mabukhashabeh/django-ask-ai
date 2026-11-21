`AskLog` now records the OAuth token issuer (`token_issuer`, from the token's
`issuer` attribute or its `iss` claim) next to `token_subject` for MCP over
HTTP, on accepted calls and on calls refused before a user is known. A
subject is unique only per issuer, so with several identity providers the
issuer is needed to tell two people with the same subject apart. The value is
stripped of control characters and truncated to 255 characters. New migration
`0006_asklog_token_issuer`. `AuditContext` gains a `token_issuer` field with an
empty default, so existing callers are unaffected.
