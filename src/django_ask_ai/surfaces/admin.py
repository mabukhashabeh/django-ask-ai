"""AskAdminMixin — ask panel on changelist and changeform.

Respects has_view_permission; assets self-hosted; CSP-safe.
"""

from __future__ import annotations

from typing import Any

from django.http import HttpRequest, HttpResponseForbidden, JsonResponse
from django.urls import path
from django.views.decorators.http import require_POST

from ..exceptions import AskError


class AskAdminMixin:
    """Mix into a ModelAdmin to add an 'ask about this' panel."""

    change_form_template = "django_ask_ai/admin_change_form.html"
    change_list_template = "django_ask_ai/admin_change_list.html"

    def get_urls(self) -> list[Any]:
        urls = super().get_urls()  # type: ignore[misc]
        opts = self.model._meta  # type: ignore[attr-defined]
        ask_view = self.admin_site.admin_view(  # type: ignore[attr-defined]
            require_POST(self._ask_view)
        )
        explain_view = self.admin_site.admin_view(  # type: ignore[attr-defined]
            require_POST(self._explain_view)
        )
        extra = [
            path("ask/", ask_view, name=f"{opts.app_label}_{opts.model_name}_ask"),
            path(
                "ask-explain/",
                explain_view,
                name=f"{opts.app_label}_{opts.model_name}_ask_explain",
            ),
        ]
        return extra + urls

    def _ask_view(self, request: HttpRequest) -> Any:
        if not self.has_view_permission(request):  # type: ignore[attr-defined]
            return HttpResponseForbidden()
        question = str(request.POST.get("question", "")).strip()
        if not question:
            return JsonResponse({"answer": "Please type a question.", "blocked": True})

        instance = None
        object_id = request.POST.get("object_id")
        if object_id:
            instance = self.get_object(request, object_id)  # type: ignore[attr-defined]

        from ..engine.pipeline import Pipeline

        try:
            result = Pipeline().run(
                question,
                user=request.user,
                model=self.model,  # type: ignore[attr-defined]
                instance=instance,
                surface="admin",
            )
        except AskError as exc:
            return JsonResponse({"answer": exc.user_message, "blocked": True})
        payload = result.to_public_dict()
        if result.generated_expression:
            payload["queryset_expr"] = result.generated_expression
        return JsonResponse(payload)

    def _explain_view(self, request: HttpRequest) -> Any:
        if not self.has_view_permission(request):  # type: ignore[attr-defined]
            return HttpResponseForbidden()
        object_id = request.POST.get("object_id")
        if not object_id:
            return JsonResponse({"answer": "No record selected.", "blocked": True})
        instance = self.get_object(request, object_id)  # type: ignore[attr-defined]
        if instance is None:
            return JsonResponse({"answer": "Record not found.", "blocked": True})
        from ..engine.explain_record import explain_record

        answer = explain_record(
            instance,
            user=request.user,
            question=str(request.POST.get("question", "")).strip(),
        )
        return JsonResponse({"answer": answer, "blocked": False, "output_type": "explain"})

    def _ask_url(self) -> str:
        from django.urls import reverse

        opts = self.model._meta  # type: ignore[attr-defined]
        return reverse(f"admin:{opts.app_label}_{opts.model_name}_ask")

    def _explain_url(self) -> str:
        from django.urls import reverse

        opts = self.model._meta  # type: ignore[attr-defined]
        return reverse(f"admin:{opts.app_label}_{opts.model_name}_ask_explain")

    def _suggestions(self) -> list[str]:
        from ..engine.suggestions import suggest_for_model

        return suggest_for_model(self.model)  # type: ignore[attr-defined]

    def changeform_view(
        self, request: Any, object_id: Any = None, form_url: str = "", extra_context: Any = None
    ) -> Any:
        extra_context = extra_context or {}
        allowed = self.has_view_permission(request)  # type: ignore[attr-defined]
        extra_context["ask_ai_enabled"] = allowed
        extra_context["ask_ai_url"] = self._ask_url()
        extra_context["ask_ai_explain_url"] = self._explain_url()
        extra_context["ask_ai_object_id"] = object_id
        extra_context["ask_ai_suggestions"] = self._suggestions() if allowed else []
        return super().changeform_view(  # type: ignore[misc]
            request, object_id, form_url, extra_context
        )

    def changelist_view(self, request: Any, extra_context: Any = None) -> Any:
        extra_context = extra_context or {}
        allowed = self.has_view_permission(request)  # type: ignore[attr-defined]
        extra_context["ask_ai_enabled"] = allowed
        extra_context["ask_ai_url"] = self._ask_url()
        extra_context["ask_ai_suggestions"] = self._suggestions() if allowed else []
        return super().changelist_view(request, extra_context)  # type: ignore[misc]
