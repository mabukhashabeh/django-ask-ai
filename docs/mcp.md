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

## Limits

- One user per server process. Per-request users over HTTP (OAuth / token
  exchange) are not built in yet; wrap `call_ask_tool` with your own
  authentication until they are.
- The tool is read-only by design; there is no write tool.
