New `django_ask_ai.surfaces.mcp_http.build_http_server` serves the `ask` MCP
tool over Streamable HTTP with a Django user per request: the `mcp` SDK
validates the OAuth bearer token, django-ask-ai checks the token was issued for
this server (RFC 8707 resource), maps it to a user with your `resolve_user`
callable and audits the call with `surface="mcp_http"`. It refuses to build
without authentication. `call_ask_tool` gains an optional `surface` argument.
