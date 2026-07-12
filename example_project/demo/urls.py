from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path
from django.views.generic import TemplateView

urlpatterns = [
    path("admin/", admin.site.urls),
    path("ask/", include("django_ask_ai.surfaces.urls")),
    path(
        "accounts/login/",
        auth_views.LoginView.as_view(template_name="login.html"),
        name="login",
    ),
    path("accounts/logout/", auth_views.LogoutView.as_view(next_page="/"), name="logout"),
    path("console/", TemplateView.as_view(template_name="console.html"), name="console"),
    path("", TemplateView.as_view(template_name="home.html"), name="home"),
]
