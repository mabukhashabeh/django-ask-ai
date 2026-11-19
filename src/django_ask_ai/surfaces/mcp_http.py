"""MCP over HTTP with a Django user per request (OAuth bearer tokens).

``manage.py ask_mcp --username alice`` binds a whole process to one user, which
fits a local stdio client. A shared HTTP endpoint serves many people, so the
user must come from each request's bearer token instead:

1. The ``mcp`` SDK's bearer middleware validates the token with *your*
   ``TokenVerifier`` (JWT check, introspection, ...) and answers 401 with the
   protected-resource metadata link when it is missing or invalid.
2. On every tool call, this module reads that request's ``AccessToken``,
   checks it was issued for this server (RFC 8707 resource / audience), maps
   it to a Django user with *your* ``resolve_user`` callable and runs ``ask``
   as that user. Nothing is cached between calls. ``AskLog`` records the
   token's client id and subject next to the user (never the token).

Every step fails closed: no token, a token for another resource, a resolver
that returns nothing or raises, and an inactive or anonymous user all give a
blocked answer before any LLM call or query.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from ..audit_context import audit_context_from_token
from ..exceptions import AskError, AskScopeError
from .mcp import TOOL_NAME, _load_server_class, _refused, call_ask_tool, require_mcp_user

logger = logging.getLogger(__name__)

SURFACE = "mcp_http"
TOOL_DESCRIPTION = (
    "Ask a read-only question about this Django project's data in plain language. "
    "Runs with the Django permissions of the user who owns the access token; "
    "writes and raw SQL are refused."
)

NO_TOKEN = "This request carries no access token."
WRONG_RESOURCE = "This access token was not issued for this server."
NO_USER = "This access token does not belong to an active user of this site."

UserResolver = Callable[[Any], Any]


def _canonical(url: Any) -> str:
    return str(url or "").strip().rstrip("/")


def user_for_access_token(
    access_token: Any, *, resource_server_url: str, resolve_user: UserResolver
) -> Any:
    """Return the active Django user for ``access_token`` or raise ``AskScopeError``.

    ``access_token`` is the SDK's ``AccessToken`` (any object with ``resource``
    works). Its ``resource`` must name this server: a token minted for another
    API is refused even if its signature is valid (no token passthrough).
    """
    if access_token is None:
        raise AskScopeError(NO_TOKEN)
    expected = _canonical(resource_server_url)
    if not expected or _canonical(getattr(access_token, "resource", None)) != expected:
        raise AskScopeError(WRONG_RESOURCE)
    try:
        user = resolve_user(access_token)
    except Exception:  # a broken resolver must never fall through to a default user
        logger.warning("MCP user resolver raised; request refused", exc_info=True)
        raise AskScopeError(NO_USER) from None
    try:
        require_mcp_user(user)
    except AskScopeError:
        raise AskScopeError(NO_USER) from None
    return user


def call_ask_tool_for_token(
    arguments: dict[str, Any] | None,
    *,
    access_token: Any,
    resource_server_url: str,
    resolve_user: UserResolver,
    agent_profile: str | None = None,
) -> dict[str, Any]:
    """Resolve the token's user, then run the ``ask`` tool as that user."""
    try:
        user = user_for_access_token(
            access_token, resource_server_url=resource_server_url, resolve_user=resolve_user
        )
    except AskError as exc:
        return _refused(exc.user_message, "unauthenticated")
    return call_ask_tool(
        arguments,
        user=user,
        surface=SURFACE,
        audit_context=audit_context_from_token(access_token),
        agent_profile=agent_profile,
    )


def username_from_subject(access_token: Any) -> Any:
    """Resolver: the token's ``sub`` is the Django username.

    Only use it when one issuer you control mints the tokens (``sub`` is
    unique per issuer, not globally). Returns ``None`` when there is no
    subject or no such user, which the caller treats as "refuse".
    """
    from django.contrib.auth import get_user_model

    subject = getattr(access_token, "subject", None)
    if not subject:
        subject = (getattr(access_token, "claims", None) or {}).get("sub")
    if not subject:
        return None
    model = get_user_model()
    try:
        return model._default_manager.get_by_natural_key(subject)
    except model.DoesNotExist:
        return None


def build_http_server(
    *,
    token_verifier: Any,
    resolve_user: UserResolver,
    issuer_url: str,
    resource_server_url: str,
    required_scopes: list[str] | None = None,
    name: str = "django-ask-ai",
    agent_profile: str | None = None,
) -> Any:
    """Return an ``mcp`` SDK server whose ``ask`` tool runs as each token's user.

    With ``agent_profile`` every call on this endpoint is narrowed to that
    ASK_AI["AGENT_PROFILES"] entry, whoever the token's user is.

    Serve it with ``server.run("streamable-http")`` or mount
    ``server.streamable_http_app()`` in your ASGI app. There is no
    unauthenticated mode: every argument that decides identity is required.
    """
    from django.core.exceptions import ImproperlyConfigured

    if token_verifier is None or resolve_user is None:
        raise ImproperlyConfigured(
            "build_http_server needs a token_verifier and a resolve_user callable; "
            "an HTTP MCP endpoint without authentication is refused."
        )
    if not _canonical(resource_server_url) or not _canonical(issuer_url):
        raise ImproperlyConfigured("build_http_server needs issuer_url and resource_server_url.")
    from ..context.agent_profiles import require_agent_profile

    require_agent_profile(agent_profile)

    server_class = _load_server_class()
    from asgiref.sync import sync_to_async
    from mcp.server.auth.middleware.auth_context import get_access_token
    from mcp.server.auth.settings import AuthSettings

    auth_options: dict[str, Any] = {
        "issuer_url": issuer_url,
        "resource_server_url": resource_server_url,
        "required_scopes": required_scopes,
    }
    if "validate_token_resource" in getattr(AuthSettings, "model_fields", {}):
        # Newer SDKs can also refuse foreign tokens in the middleware; we check again per call.
        auth_options["validate_token_resource"] = True
    server = server_class(name, token_verifier=token_verifier, auth=AuthSettings(**auth_options))
    run_tool = sync_to_async(call_ask_tool_for_token, thread_sensitive=True)

    @server.tool(name=TOOL_NAME, description=TOOL_DESCRIPTION)
    async def ask(question: str) -> dict[str, Any]:
        # Read the token in the request's own context, before leaving the event loop.
        return await run_tool(
            {"question": question},
            access_token=get_access_token(),
            resource_server_url=resource_server_url,
            resolve_user=resolve_user,
            agent_profile=agent_profile,
        )

    return server
