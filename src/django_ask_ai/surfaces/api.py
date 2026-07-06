"""DRF-optional REST API. Scope always derives from the user, never payload."""

from __future__ import annotations

from typing import Any

from ..conf import ask_settings
from ..exceptions import AskError


def _require_drf() -> None:
    try:
        import rest_framework  # noqa: F401
    except ImportError as exc:  # pragma: no cover
        raise ImportError('The REST API requires: pip install "django-ask-ai[drf]".') from exc


def get_views() -> tuple[Any, Any]:
    """Build (AskView, CapabilitiesView) lazily so DRF stays optional."""
    _require_drf()
    from rest_framework import status
    from rest_framework.permissions import IsAuthenticated
    from rest_framework.response import Response
    from rest_framework.throttling import SimpleRateThrottle
    from rest_framework.views import APIView

    class AskThrottle(SimpleRateThrottle):
        scope = "ask_ai"

        def get_cache_key(self, request: Any, view: Any) -> str | None:
            if not request.user or not request.user.is_authenticated:
                return None
            return self.cache_format % {"scope": self.scope, "ident": request.user.pk}

        def get_rate(self) -> str:
            return str(ask_settings.API_THROTTLE_RATE)

    class AskView(APIView):
        permission_classes = [IsAuthenticated]
        throttle_classes = [AskThrottle]

        def post(self, request: Any) -> Response:
            question = str(request.data.get("question", "")).strip()
            if not question:
                return Response(
                    {"error": "question is required"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            session = self._get_session(request)

            from ..engine.pipeline import Pipeline

            try:
                result = Pipeline().run(
                    question,
                    user=request.user,
                    surface="api",
                    session=session,
                )
            except AskError as exc:
                return Response(
                    {"answer": exc.user_message, "blocked": True},
                    status=status.HTTP_200_OK,
                )
            payload = result.to_public_dict()
            if session is not None and result.answer:
                session.append_turn(question, result.answer)
                payload["session_id"] = session.session_id
            if isinstance(result.payload, list) and result.output_type == "queryset_expr":
                payload["table"] = _as_table(result.payload)
            if result.chart is not None:
                payload["chart"] = result.chart
            return Response(payload)

        @staticmethod
        def _get_session(request: Any) -> Any:
            from ..session import ConversationSession

            session_id = str(request.data.get("session_id", "")).strip()
            if session_id:
                session = ConversationSession.load(
                    session_id, user_id=getattr(request.user, "pk", None)
                )
                if session:
                    return session
            from ..context.scopes import resolve_scope_for_user

            try:
                scope = resolve_scope_for_user(request.user)
            except AskError:
                return None
            return ConversationSession.create(user=request.user, scope_name=scope.name)

    class CapabilitiesView(APIView):
        permission_classes = [IsAuthenticated]

        def get(self, request: Any) -> Response:
            from .capabilities import build_capabilities

            try:
                return Response(build_capabilities(request.user))
            except AskError as exc:
                return Response(
                    {"error": exc.user_message},
                    status=status.HTTP_403_FORBIDDEN,
                )

    return AskView, CapabilitiesView


def _as_table(rows: list[Any]) -> dict[str, Any]:
    """Frontend-agnostic columns + data envelope."""
    if not rows or not isinstance(rows[0], dict):
        return {"columns": [], "data": rows}
    columns = list(rows[0].keys())
    return {"columns": columns, "data": [[r.get(c) for c in columns] for r in rows]}
