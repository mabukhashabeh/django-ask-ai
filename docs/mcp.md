# MCP server

`django-ask-ai` can expose `ask` as a [Model Context Protocol](https://modelcontextprotocol.io)
tool, so an editor or agent (Claude, Cursor, Copilot, …) can ask questions about
your data **as a specific Django user** instead of being handed a database
connection or a shared service account.

```bash
pip install "django-ask-ai[mcp]"
python manage.py ask_mcp --username alice
```

The command speaks MCP over stdio. Point your MCP client at it, for example:

```json
{
  "mcpServers": {
    "my-project": {
      "command": "python",
      "args": ["manage.py", "ask_mcp", "--username", "alice"]
    }
  }
}
```

## What the tool guarantees

| Rule | How |
| --- | --- |
| Runs as one user | The user is fixed when the server starts; the tool has a single `question` argument. Extra arguments such as `scope` or `user` are refused. |
| Same rules as every other surface | alice's Group decides the scope; with `REQUIRE_VIEW_PERMISSION` (on by default) she needs `view_<model>` for every model a query touches; writes, raw SQL and `.using()` are refused by the validator. |
| Fails closed | No user, `AnonymousUser` or an inactive user → a blocked answer, no LLM call, no query. (`ask(user=None)` is a trusted in-process call with the `default` scope, so the MCP surface never passes `None` through.) |
| Audited | Every call writes an `AskLog` row with `surface="mcp"` and alice as the user. |
| Refusals are answers | Blocked questions return `{"blocked": true, "answer": "..."}` so the calling model sees why, not a transport error. |

## Using the tool from your own server

`call_ask_tool` has no dependency on the MCP SDK. Use it from any MCP server or
agent framework once *your* code has authenticated the user (for example from
an OAuth token):

```python
from django_ask_ai.surfaces.mcp import TOOL_INPUT_SCHEMA, call_ask_tool

result = call_ask_tool({"question": "orders shipped this week?"}, user=request_user)
```

`build_server(user)` returns a ready SDK server (`MCPServer` on mcp 2.x,
`FastMCP` on mcp 1.x) if you want to choose another transport.

## Many users over HTTP (one token, one user, per request)

A shared HTTP endpoint serves many people, so the user must come from each
request's OAuth access token, not from the process. `build_http_server` builds
on the `mcp` SDK's own authorization support (bearer middleware, protected
resource metadata) and adds the Django side:

```python
from django_ask_ai.surfaces.mcp_http import build_http_server, username_from_subject

server = build_http_server(
    token_verifier=MyTokenVerifier(),        # yours: JWT check or introspection
    resolve_user=username_from_subject,      # or your own token -> User callable
    issuer_url="https://auth.example.com",
    resource_server_url="https://shop.example.com/mcp",
    required_scopes=["ask:read"],
)
server.run("streamable-http")               # or mount server.streamable_http_app()
```

| Step | Who does it | Fails closed when |
| --- | --- | --- |
| Validate the token, answer 401 with `WWW-Authenticate: Bearer resource_metadata=...` | the `mcp` SDK, with your `TokenVerifier` | no token, bad signature, expired, missing scope |
| Check the token was issued for *this* server (RFC 8707 resource / audience) | django-ask-ai, on every call | `AccessToken.resource` is missing or names another server |
| Check the token comes from a trusted issuer (when `expected_issuers` applies) | django-ask-ai, on every call | the issuer is missing or not in the list |
| Map the token to a Django user | your `resolve_user(access_token)` | it returns `None`, raises, or returns an inactive or anonymous user |
| Run `ask` with that user's Groups and permissions | the normal pipeline | the usual validator and permission rules |
| Audit | `AskLog` with `surface="mcp_http"`, that user, the token's `client_id`, `token_subject` and `token_issuer` | — |
| Audit refusals | `AskLog` with no user, `blocked_stage="auth"`, `error_detail` = `no_token`, `wrong_resource`, `wrong_issuer` or `no_user`, plus the token's `client_id`, `token_subject` and `token_issuer` | — |

Rules worth knowing:

- There is no unauthenticated mode. `build_http_server` raises
  `ImproperlyConfigured` without a token verifier, a resolver, an issuer and
  the server's own URL.
- Your `TokenVerifier` must set `AccessToken.resource` to the audience the
  token was issued for. A token without it is refused, so a token minted for
  another API cannot be replayed here.
- The user is resolved on every tool call and never cached in the process,
  so two people calling the same server at once each get their own scope.
- `username_from_subject` treats the token's `sub` as the username. Use it only
  when one issuer you control mints the tokens (`sub` is unique per issuer).
- `call_ask_tool_for_token` is the same logic without the SDK, for other
  frameworks.
- Each `AskLog` row also stores which OAuth client asked (`client_id`, else
  the `azp` claim) and the token's subject (`sub`). Two clients acting for the
  same user can then be told apart, and a misbehaving client found and revoked
  at your authorization server. Both values are stripped of control characters
  and truncated (200 and 255 characters), because a client can choose its own
  id. The bearer token itself is never stored. Filter with
  `AskLog.objects.filter(client_id="...")` or search by client id in the admin.
- The token's issuer (`issuer` attribute, else the `iss` claim) is stored in
  `token_issuer`, cleaned and truncated to 255 characters. A subject is unique
  only per issuer, so with more than one identity provider the pair
  (`token_issuer`, `token_subject`) is what identifies the person. Set
  `AccessToken.claims["iss"]` in your `TokenVerifier` to have it recorded.
- `expected_issuers` lists the authorization servers whose tokens may name a
  user. A token from any other issuer, or with no issuer, is refused before
  `resolve_user` runs and audited as `wrong_issuer`. Issuers match exactly
  (a trailing slash is ignored; `https://login.example.com.evil.test` does not
  match `https://login.example.com`).
  - With the built-in `username_from_subject` resolver it defaults to
    `[issuer_url]`, so a second identity provider your verifier happens to
    accept cannot log in as a local username. Your verifier must then set
    `claims["iss"]`.
  - With your own resolver there is no default check; pass the list when your
    verifier accepts tokens from more than one issuer.
  - An empty list raises `ImproperlyConfigured`.
  - `call_ask_tool_for_token(..., expected_issuers=[...])` does the same
    without the SDK.

## Narrowing the tool with an agent profile

A client acting for a person can be given less than that person can read.
Define a profile in `ASK_AI["AGENT_PROFILES"]` (see
[Scopes](scopes.md#agent-profiles-less-than-the-user-opt-in)) and start the
server with it:

```bash
python manage.py ask_mcp --username alice --agent-profile orders-bot
```

`build_server(user, agent_profile="orders-bot")` and
`build_http_server(..., agent_profile="orders-bot")` do the same in code.
Every call is then limited to the profile's models and loses its excluded
fields, on top of the user's scope and permissions, and is audited with
`scope="<scope>+agent:orders-bot"`. The profile is fixed by the server; a
tool argument cannot set it. An unknown profile stops the server at start-up.

## Limits

- The tool is read-only by design; there is no write tool.
- `manage.py ask_mcp` still serves stdio for one user; the HTTP server is built
  in your own code with `build_http_server`.
- The stdio tool (`manage.py ask_mcp`) leaves `client_id` empty: a stdio client
  only names itself, which is not proof of identity.
- Calls refused before a user is known (no token, a token for another
  server or from an untrusted issuer, an unknown or inactive user) are written to `AskLog` with no user,
  `blocked_stage="auth"` and the reason in `error_detail`. Requests whose token
  fails verification never reach the tool: the SDK answers 401, so those stay
  in your web server or authorization server logs. Find refusals with
  `AskLog.objects.filter(surface="mcp_http", blocked_stage="auth")`.
- An HTTP endpoint applies one agent profile to every token. Choosing a
  profile per OAuth client or token scope is left to your own wrapper around
  `call_ask_tool_for_token`.
