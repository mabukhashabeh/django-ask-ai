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

With ``expected_issuers`` set, a token whose issuer (``issuer`` attribute,
else the ``iss`` claim) is not in that list is refused before the user is
resolved: a subject means a person only together with the issuer that minted
it. ``build_http_server`` turns this on for the built-in
``username_from_subject`` resolver, trusting only its ``issuer_url``.

Every step fails closed: no token, a token for another resource or issuer, a resolver
that returns nothing or raises, and an inactive or anonymous user all give a
blocked answer before any LLM call or query. Each of these refusals is still
written to ``AskLog`` (no user, ``blocked_stage="auth"``, the reason in
``error_detail``), so a replayed or mis-issued token leaves a trace.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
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
WRONG_ISSUER = "This access token was not issued by a trusted authorization server."
NO_USER = "This access token does not belong to an active user of this site."

UserResolver = Callable[[Any], Any]

# Why a call was refused before a user was known; stored in AskLog.error_detail.
REFUSAL_REASONS = {
    NO_TOKEN: "no_token",
    WRONG_RESOURCE: "wrong_resource",
    WRONG_ISSUER: "wrong_issuer",
    NO_USER: "no_user",
}
# The question text of an unauthenticated call is capped before it is stored.
REFUSED_QUESTION_MAX = 2000


def _canonical(url: Any) -> str:
    return str(url or "").strip().rstrip("/")


def _token_issuer(access_token: Any) -> str:
    """The issuer the verifier reported: ``issuer`` attribute, else the ``iss`` claim."""
    issuer = getattr(access_token, "issuer", None)
    if not issuer:
        issuer = (getattr(access_token, "claims", None) or {}).get("iss")
    return _canonical(issuer)


def _issuer_set(expected_issuers: Iterable[str] | None) -> frozenset[str] | None:
    if expected_issuers is None:
        return None
    return frozenset(c for c in (_canonical(i) for i in expected_issuers) if c)


def user_for_access_token(
    access_token: Any,
    *,
    resource_server_url: str,
    resolve_user: UserResolver,
    expected_issuers: Iterable[str] | None = None,
) -> Any:
    """Return the active Django user for ``access_token`` or raise ``AskScopeError``.

    ``access_token`` is the SDK's ``AccessToken`` (any object with ``resource``
    works). Its ``resource`` must name this server: a token minted for another
    API is refused even if its signature is valid (no token passthrough).
    With ``expected_issuers``, the token's issuer must be one of them (exact
    match after removing a trailing slash); a token with no issuer is refused.
    ``None`` skips the issuer check.
    """
    if access_token is None:
        raise AskScopeError(NO_TOKEN)
    expected = _canonical(resource_server_url)
    if not expected or _canonical(getattr(access_token, "resource", None)) != expected:
        raise AskScopeError(WRONG_RESOURCE)
    trusted = _issuer_set(expected_issuers)
    if trusted is not None and _token_issuer(access_token) not in trusted:
        raise AskScopeError(WRONG_ISSUER)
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
    expected_issuers: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Resolve the token's user, then run the ``ask`` tool as that user."""
    try:
        user = user_for_access_token(
            access_token,
            resource_server_url=resource_server_url,
            resolve_user=resolve_user,
            expected_issuers=expected_issuers,
        )
    except AskError as exc:
        _audit_token_refusal(arguments, access_token, exc)
        return _refused(exc.user_message, "unauthenticated")
    return call_ask_tool(
        arguments,
        user=user,
        surface=SURFACE,
        audit_context=audit_context_from_token(access_token),
        agent_profile=agent_profile,
    )


def _audit_token_refusal(
    arguments: dict[str, Any] | None, access_token: Any, exc: AskError
) -> None:
    """Write one blocked ``AskLog`` row for a call refused before a user is known.

    The row has no user and no scope. It keeps the reason, the token's client
    id, subject and issuer (cleaned by ``AuditContext``) and the capped question; the
    bearer token itself is never read. Auditing must never change the answer,
    so any failure here is logged and swallowed.
    """
    from ..conf import ask_settings

    if not ask_settings.AUDIT:
        return
    try:
        from ..models import AskLog

        context = audit_context_from_token(access_token)
        question = str((arguments or {}).get("question") or "")[:REFUSED_QUESTION_MAX]
        AskLog.objects.create(
            user=None,
            scope="",
            surface=SURFACE,
            question=question,
            question_hash=AskLog.hash_text(question),
            answer_preview=exc.user_message[:500],
            blocked=True,
            blocked_stage="auth",
            error_class=type(exc).__name__,
            error_detail=REFUSAL_REASONS.get(exc.user_message, "unauthenticated"),
            client_id=context.client_id,
            token_subject=context.token_subject,
            token_issuer=context.token_issuer,
        )
    except Exception:  # auditing must never break refusing
        logger.warning("Could not audit a refused MCP call", exc_info=True)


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
    expected_issuers: Iterable[str] | None = None,
) -> Any:
    """Return an ``mcp`` SDK server whose ``ask`` tool runs as each token's user.

    With ``agent_profile`` every call on this endpoint is narrowed to that
    ASK_AI["AGENT_PROFILES"] entry, whoever the token's user is.

    ``expected_issuers`` lists the authorization servers whose tokens may
    name a user here. Left out, it defaults to ``[issuer_url]`` when
    ``resolve_user`` is the built-in ``username_from_subject`` (which trusts
    ``sub`` blindly) and to no issuer check for your own resolver. An empty
    list is a configuration error.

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

    if expected_issuers is None and resolve_user is username_from_subject:
        expected_issuers = [issuer_url]
    if expected_issuers is not None:
        expected_issuers = sorted(_issuer_set(expected_issuers) or ())
        if not expected_issuers:
            raise ImproperlyConfigured(
                "expected_issuers is empty: no token could ever be accepted. "
                "List the issuers you trust, or leave it out."
            )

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
            expected_issuers=expected_issuers,
        )

    return server
