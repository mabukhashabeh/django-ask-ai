from __future__ import annotations

from django.apps import AppConfig


class DjangoAskAIConfig(AppConfig):
    name = "django_ask_ai"
    verbose_name = "Ask AI"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from django.core.signals import setting_changed

        from .conf import ask_settings

        def _reload_ask_settings(*args, **kwargs) -> None:
            if kwargs.get("setting") in (None, "ASK_AI"):
                ask_settings.reload()

        setting_changed.connect(_reload_ask_settings, dispatch_uid="ask_ai_settings_reload")

        ask_settings.reload()
        ask_settings.validate()

        # invalidate schema caches when migrations run (aggregate cache keys
        # already include schema hash, so they miss after migrate naturally)
        from django.db.models.signals import post_migrate

        from .introspect.schema import invalidate_schema_cache

        post_migrate.connect(invalidate_schema_cache, dispatch_uid="ask_ai_schema_invalidate")

        # autodiscover per-app ask_context.py modules
        from .context.business import autodiscover_ask_context

        autodiscover_ask_context()
