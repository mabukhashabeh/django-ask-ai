"""Plain-Django widget endpoint (no DRF requirement, CSRF-protected)."""

from __future__ import annotations

import json
from typing import Any

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponseBadRequest, JsonResponse
from django.views.decorators.http import require_POST

from ..exceptions import AskError


@login_required
@require_POST
def widget_ask_view(request: HttpRequest) -> Any:
    """POST {question} -> {answer}. Session auth + CSRF; scope from user."""
    if request.content_type == "application/json":
        try:
            data = json.loads(request.body.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return HttpResponseBadRequest("invalid JSON")
    else:
        data = request.POST
    question = str(data.get("question", "")).strip()
    if not question:
        return HttpResponseBadRequest("question is required")

    from ..engine.pipeline import Pipeline

    try:
        result = Pipeline().run(question, user=request.user, surface="widget")
    except AskError as exc:
        return JsonResponse({"answer": exc.user_message, "blocked": True})
    return JsonResponse(result.to_public_dict())
