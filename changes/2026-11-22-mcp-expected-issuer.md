MCP over HTTP can now refuse tokens from untrusted issuers. `build_http_server`,
`call_ask_tool_for_token` and `user_for_access_token` take `expected_issuers`, a
list of authorization server URLs. A token whose issuer (`issuer` attribute,
else the `iss` claim) is missing or not in the list is refused before the user
is resolved, with no LLM call, and audited with `error_detail="wrong_issuer"`.
With the built-in `username_from_subject` resolver, `build_http_server` defaults
the list to `[issuer_url]`, so tokens without an `iss` claim are refused there;
custom resolvers keep the previous behaviour unless the list is passed. An empty
list raises `ImproperlyConfigured`.
