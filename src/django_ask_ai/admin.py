"""Admin registration — audit log + certified questions only."""

from __future__ import annotations

from django.contrib import admin, messages
from django.db.models import Count, Sum
from django.db.models.functions import TruncDate
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import path

from .models import AskLog, CertifiedQuestion, MetricSnapshot
from .surfaces.admin import AskAdminMixin  # noqa: F401 - public re-export


@admin.register(AskLog)
class AskLogAdmin(admin.ModelAdmin):
    change_list_template = "django_ask_ai/asklog_change_list.html"
    list_display = (
        "created_at",
        "user",
        "scope",
        "surface",
        "question",
        "output_type",
        "blocked",
        "duration_ms",
    )
    list_filter = ("scope", "surface", "blocked", "output_type")
    search_fields = ("question", "question_hash", "client_id")
    readonly_fields = [f.name for f in AskLog._meta.fields]
    date_hierarchy = "created_at"
    actions = ["certify_selected"]

    def has_add_permission(self, request):  # noqa: ANN001, ANN201
        return False

    def has_change_permission(self, request, obj=None):  # noqa: ANN001, ANN201
        return False

    def get_urls(self):
        urls = super().get_urls()
        custom = [
            path(
                "analytics/",
                self.admin_site.admin_view(self.analytics_view),
                name="django_ask_ai_asklog_analytics",
            ),
            path(
                "capabilities/",
                self.admin_site.admin_view(self.capabilities_view),
                name="django_ask_ai_asklog_capabilities",
            ),
        ]
        return custom + urls

    def capabilities_view(self, request: HttpRequest) -> HttpResponse:
        from .exceptions import AskError
        from .surfaces.capabilities import build_capabilities

        try:
            caps = build_capabilities(request.user)
            error = ""
        except AskError as exc:
            caps = {
                "scope": "—",
                "description": "",
                "data_mode": "—",
                "topics": [],
                "suggestions": [],
            }
            error = exc.user_message
        context = {
            **self.admin_site.each_context(request),
            "title": "Ask AI capabilities — what you can ask",
            "capabilities": caps,
            "capabilities_error": error,
            "opts": self.model._meta,
        }
        return render(request, "django_ask_ai/admin_capabilities.html", context)

    @admin.action(description="Certify selected successful questions")
    def certify_selected(self, request, queryset):  # noqa: ANN001, ANN201
        created = 0
        skipped = 0
        for log in queryset:
            if log.blocked or not log.generated_expression or log.output_type != "queryset_expr":
                skipped += 1
                continue
            try:
                CertifiedQuestion.certify_from_log(log, user=request.user)
                created += 1
            except Exception:  # noqa: BLE001
                skipped += 1
        self.message_user(
            request,
            f"Certified {created} question(s); skipped {skipped}.",
            messages.SUCCESS if created else messages.WARNING,
        )

    def analytics_view(self, request: HttpRequest) -> HttpResponse:
        top_questions = (
            AskLog.objects.values("question").annotate(n=Count("id")).order_by("-n")[:15]
        )
        top_refused = (
            AskLog.objects.filter(blocked=True)
            .values("question", "error_class")
            .annotate(n=Count("id"))
            .order_by("-n")[:15]
        )
        by_scope = (
            AskLog.objects.values("scope")
            .annotate(
                n=Count("id"),
                tokens_in_sum=Sum("tokens_in"),
                tokens_out_sum=Sum("tokens_out"),
            )
            .order_by("-n")
        )
        by_day = (
            AskLog.objects.annotate(day=TruncDate("created_at"))
            .values("day")
            .annotate(n=Count("id"))
            .order_by("-day")[:14]
        )
        context = {
            **self.admin_site.each_context(request),
            "title": "Ask AI analytics — what the organization is trying to learn",
            "top_questions": list(top_questions),
            "top_refused": list(top_refused),
            "by_scope": list(by_scope),
            "by_day": list(by_day),
            "opts": self.model._meta,
        }
        return render(request, "django_ask_ai/admin_analytics.html", context)


@admin.register(CertifiedQuestion)
class CertifiedQuestionAdmin(admin.ModelAdmin):
    list_display = (
        "question",
        "scope",
        "model_label",
        "active",
        "watched",
        "schema_hash",
        "certified_by",
        "updated_at",
    )
    list_filter = ("active", "watched", "scope")
    search_fields = ("question", "expression", "model_label")
    readonly_fields = ("question_norm", "schema_hash", "created_at", "updated_at", "source_log")
    actions = ["deactivate", "reactivate", "watch", "unwatch"]

    @admin.action(description="Deactivate selected")
    def deactivate(self, request, queryset):  # noqa: ANN001, ANN201
        queryset.update(active=False)

    @admin.action(description="Reactivate selected")
    def reactivate(self, request, queryset):  # noqa: ANN001, ANN201
        from .introspect.schema import compute_schema_hash

        queryset.update(active=True, schema_hash=compute_schema_hash())

    @admin.action(description="Watch for anomalies")
    def watch(self, request, queryset):  # noqa: ANN001, ANN201
        queryset.update(watched=True)

    @admin.action(description="Stop watching")
    def unwatch(self, request, queryset):  # noqa: ANN001, ANN201
        queryset.update(watched=False)


@admin.register(MetricSnapshot)
class MetricSnapshotAdmin(admin.ModelAdmin):
    list_display = ("certified_question", "value", "captured_at")
    list_filter = ("captured_at",)
    readonly_fields = ("certified_question", "value", "captured_at")
    date_hierarchy = "captured_at"

    def has_add_permission(self, request):  # noqa: ANN001, ANN201
        return False

    def has_change_permission(self, request, obj=None):  # noqa: ANN001, ANN201
        return False
