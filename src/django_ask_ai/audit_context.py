"""Who made a call, besides the Django user: extra fields for ``AskLog``.

A shared MCP endpoint is called by several OAuth clients (a desktop app, an
IDE, a script) on behalf of the same user. Recording only the user makes it
impossible to tell which client asked, or which one to revoke. An
``AuditContext`` carries the client id and the token subject into the audit
row. It never carries the bearer token itself.

Client ids can be chosen by the client (dynamic client registration), so
values are stripped of control characters and truncated before storage.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

CLIENT_ID_MAX = 200
SUBJECT_MAX = 255


def _clean(value: Any, limit: int) -> str:
    text = "" if value is None else str(value)
    text = "".join(ch for ch in text if ch.isprintable())
    return text.strip()[:limit]


@dataclass(frozen=True)
class AuditContext:
    """Caller details stored next to the user on each ``AskLog`` row."""

    client_id: str = ""
    token_subject: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "client_id", _clean(self.client_id, CLIENT_ID_MAX))
        object.__setattr__(self, "token_subject", _clean(self.token_subject, SUBJECT_MAX))


def audit_context_from_token(access_token: Any) -> AuditContext:
    """Build an ``AuditContext`` from an OAuth access token.

    Reads ``client_id`` (else the ``azp`` claim) and ``subject`` (else the
    ``sub`` claim). Works with the ``mcp`` SDK's ``AccessToken`` or any object
    with those attributes. The raw ``token`` attribute is never read.
    """
    if access_token is None:
        return AuditContext()
    claims = getattr(access_token, "claims", None) or {}
    client_id = getattr(access_token, "client_id", None) or claims.get("azp")
    subject = getattr(access_token, "subject", None) or claims.get("sub")
    return AuditContext(client_id=client_id or "", token_subject=subject or "")
