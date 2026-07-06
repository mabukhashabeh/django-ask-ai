"""URLconf for the ask API + widget POST endpoint.

Usage: ``path("ask/", include("django_ask_ai.surfaces.urls"))``.

The DRF endpoints are mounted only when djangorestframework is installed;
the plain-Django widget endpoint is always available.
"""

from __future__ import annotations

from django.urls import path

from .views import widget_ask_view

app_name = "django_ask_ai"

urlpatterns = [
    path("widget/", widget_ask_view, name="widget"),
]

try:
    from .api import get_views

    AskView, CapabilitiesView = get_views()
    urlpatterns += [
        path("", AskView.as_view(), name="ask"),
        path("capabilities/", CapabilitiesView.as_view(), name="capabilities"),
    ]
except ImportError:
    pass
