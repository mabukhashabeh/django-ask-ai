"""Short-lived API conversation sessions — stored in Django cache, not the DB."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from .cache_store import get_json, set_json
from .conf import ask_settings


@dataclass
class ConversationSession:
    session_id: str
    user_id: int | None
    scope: str
    history: list[dict[str, str]] = field(default_factory=list)

    MAX_TURNS = 6
    _KIND = "session"

    @classmethod
    def load(cls, session_id: str, *, user_id: int | None) -> ConversationSession | None:
        data = get_json(cls._KIND, session_id)
        if not data:
            return None
        if user_id is not None and data.get("user_id") != user_id:
            return None
        return cls(
            session_id=session_id,
            user_id=data.get("user_id"),
            scope=str(data.get("scope") or ""),
            history=list(data.get("history") or []),
        )

    @classmethod
    def create(cls, *, user: Any, scope_name: str) -> ConversationSession:
        uid = getattr(user, "pk", None)
        session = cls(session_id=uuid.uuid4().hex, user_id=uid, scope=scope_name)
        session.save()
        return session

    def save(self) -> None:
        set_json(
            self._KIND,
            self.session_id,
            {
                "user_id": self.user_id,
                "scope": self.scope,
                "history": self.history,
            },
            timeout=int(ask_settings.SESSION_TTL_S),
        )

    def append_turn(self, question: str, answer: str) -> None:
        self.history = (self.history + [{"q": question[:500], "a": answer[:1000]}])[
            -self.MAX_TURNS :
        ]
        self.save()
