from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("ask/", include("django_ask_ai.surfaces.urls")),
]
