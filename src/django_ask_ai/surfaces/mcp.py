"""MCP tool surface: ask() over the Model Context Protocol, as a Django user.

The tool always runs on behalf of one authenticated, active Django user that
the *server* decides (for example the ``--username`` given to
``manage.py ask_mcp``). The MCP client only sends a question: identity and
scope never come from tool arguments, exactly like the REST API.

``call_ask_tool`` is transport-agnostic and has no third-party dependency, so
any MCP server or agent framework can wrap it. ``build_server`` wires it into
the official ``mcp`` Python SDK (1.x ``FastMCP`` or 2.x ``MCPServer``) (``pip install "django-ask-ai[mcp]"``).
"""

from __future__ import annotations

from typing import Any

from ..exceptions import AskError

TOOL_NAME = "ask"
TOOL_DESCRIPTION = (
    "Ask a read-only question about this Django project's data in plain language. "
    "Runs with the Django permissions of the user this server was started for; "
    "writes and raw SQL are refused."
)
TOOL_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"question": {"type": "string", "minLength": 1}},
    "required": ["question"],
    "additionalProperties": False,
}

NOT_SIGNED_IN = "This MCP server is not bound to an active Django user."


def _refused(message: str, reason: str) -> dict[str, Any]:
    return {"answer": message, "blocked": True, "refusal": reason}


def require_mcp_user(user: Any) -> None:
    """Fail closed unless ``user`` is an authenticated, active Django user.

    ``ask(user=None)`` is a trusted in-process call that uses the "default"
    scope, so an MCP surface must never pass ``None`` (or AnonymousUser)
    through to the pipeline.
    """
    from ..exceptions import AskScopeError

    if (
        user is None
        or not getattr(user, "is_authenticated", False)
        or not getattr(user, "is_active", False)
    ):
        raise AskScopeError(NOT_SIGNED_IN)


def call_ask_tool(
    arguments: dict[str, Any] | None,
    *,
    user: Any,
    surface: str = "mcp",
    audit_context: Any = None,
    agent_profile: str | None = None,
) -> dict[str, Any]:
    """Run the ``ask`` tool for ``user`` and return a JSON-safe result.

    ``agent_profile`` (set by the server, never by the client) narrows what
    the tool may read to an ASK_AI["AGENT_PROFILES"] entry.

    Refusals come back as ``{"blocked": True, ...}`` rather than exceptions,
    so the calling model sees a plain answer instead of a transport error.
    """
    try:
        require_mcp_user(user)
    except AskError as exc:
        return _refused(exc.user_message, "unauthenticated")

    arguments = arguments or {}
    unexpected = sorted(set(arguments) - {"question"})
    if unexpected:
        # e.g. "scope" or "user": identity is fixed by the server, never the payload
        return _refused(
            "Only a question can be sent; scope and user are set by the server.",
            "unexpected_arguments",
        )
    question = str(arguments.get("question") or "").strip()
    if not question:
        return _refused("A question is required.", "missing_question")

    from ..engine.pipeline import Pipeline
    from .api import _as_table

    try:
        result = Pipeline().run(
            question,
            user=user,
            surface=surface,
            audit_context=audit_context,
            agent_profile=agent_profile,
        )
    except AskError as exc:
        return _refused(exc.user_message, "blocked")
    payload = result.to_public_dict()
    payload["scope"] = result.scope
    if isinstance(result.payload, list) and result.output_type == "queryset_expr":
        payload["table"] = _as_table(result.payload)
    return payload


def build_server(
    user: Any, *, name: str = "django-ask-ai", agent_profile: str | None = None
) -> Any:
    """Return an ``mcp`` SDK server exposing ``ask`` for one Django user.

    With ``agent_profile`` every call is narrowed to that profile.
    """
    from ..context.agent_profiles import require_agent_profile

    require_mcp_user(user)
    require_agent_profile(agent_profile)
    server_class = _load_server_class()

    from asgiref.sync import sync_to_async

    server = server_class(name)
    # The SDK runs tools inside an event loop; the ORM must run outside it.
    run_tool = sync_to_async(call_ask_tool, thread_sensitive=True)

    @server.tool(name=TOOL_NAME, description=TOOL_DESCRIPTION)
    async def ask(question: str) -> dict[str, Any]:
        return await run_tool({"question": question}, user=user, agent_profile=agent_profile)

    return server


def _load_server_class() -> Any:
    """``MCPServer`` from mcp 2.x, else ``FastMCP`` from mcp 1.x."""
    try:
        from mcp.server.mcpserver import MCPServer

        return MCPServer
    except ImportError:
        pass
    try:
        from mcp.server.fastmcp import FastMCP

        return FastMCP
    except ImportError as exc:
        raise ImportError('The MCP server requires: pip install "django-ask-ai[mcp]".') from exc
