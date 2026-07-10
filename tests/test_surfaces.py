"""Surface tests: DRF API, widget endpoint, admin mixin, REPL command."""

import json

import pytest
from django.core.management import call_command

from django_ask_ai.testing import mock_llm

pytestmark = pytest.mark.django_db


class TestWidgetEndpoint:
    URL = "/ask/widget/"

    def test_requires_login(self, client):
        response = client.post(self.URL, {"question": "hi"})
        assert response.status_code == 302  # redirect to login

    def test_requires_post(self, client, support_user):
        client.force_login(support_user)
        response = client.get(self.URL)
        assert response.status_code == 405

    def test_answers_question(self, client, support_user, shop_data):
        client.force_login(support_user)
        with mock_llm(
            returns=[
                {"type": "queryset_expr", "value": "Order.objects.count()"},
                "There are 4 orders.",
            ]
        ):
            response = client.post(
                self.URL,
                json.dumps({"question": "how many orders?"}),
                content_type="application/json",
            )
        assert response.status_code == 200
        data = response.json()
        assert data["answer"] == "There are 4 orders."
        assert not data["blocked"]

    def test_scope_comes_from_user_not_payload(self, client, support_user, shop_data):
        client.force_login(support_user)
        # payload tries to force "default" scope and invent Payroll; support
        # scope still applies and Payroll stays outside the allowlist
        with mock_llm(
            returns={
                "type": "queryset_expr",
                "value": "Payroll.objects.count()",
                "explanation": "x",
            }
        ):
            response = client.post(
                self.URL,
                json.dumps({"question": "payroll salaries please", "scope": "default"}),
                content_type="application/json",
            )
        data = response.json()
        assert data["blocked"]

    def test_empty_question_rejected(self, client, support_user):
        client.force_login(support_user)
        response = client.post(
            self.URL, json.dumps({"question": ""}), content_type="application/json"
        )
        assert response.status_code == 400


class TestDRFAPI:
    URL = "/ask/"
    CAP_URL = "/ask/capabilities/"

    def test_requires_auth(self, client):
        response = client.post(self.URL, {"question": "hi"})
        assert response.status_code in (401, 403)

    def test_ask_flow(self, client, support_user, shop_data):
        client.force_login(support_user)
        with mock_llm(
            returns=[
                {"type": "queryset_expr", "value": "Order.objects.count()"},
                "4 orders.",
            ]
        ):
            response = client.post(
                self.URL,
                json.dumps({"question": "how many orders?"}),
                content_type="application/json",
            )
        assert response.status_code == 200
        data = response.json()
        assert "4" in data["answer"]
        assert "session_id" in data

    def test_session_follow_up(self, client, support_user, shop_data):
        client.force_login(support_user)
        with mock_llm(
            returns=[
                {"type": "queryset_expr", "value": "Order.objects.count()"},
                "4 orders.",
            ]
        ):
            first = client.post(
                self.URL,
                json.dumps({"question": "how many orders?"}),
                content_type="application/json",
            ).json()
        session_id = first["session_id"]

        with mock_llm(returns=[{"type": "prose_answer", "value": "As said, 4."}]) as provider:
            second = client.post(
                self.URL,
                json.dumps({"question": "and again?", "session_id": session_id}),
                content_type="application/json",
            ).json()
        assert second["session_id"] == session_id
        _system, prompt = provider.seen_prompts[0]
        assert "how many orders?" in prompt  # history injected

    def test_session_not_leaked_across_users(self, client, support_user, superuser, shop_data):
        client.force_login(support_user)
        with mock_llm(returns=[{"type": "prose_answer", "value": "a"}]):
            first = client.post(
                self.URL,
                json.dumps({"question": "what is an order?"}),
                content_type="application/json",
            ).json()
        session_id = first["session_id"]

        client.force_login(superuser)
        with mock_llm(returns=[{"type": "prose_answer", "value": "b"}]):
            second = client.post(
                self.URL,
                json.dumps({"question": "what is an order?", "session_id": session_id}),
                content_type="application/json",
            ).json()
        assert second["session_id"] != session_id

    def test_capabilities(self, client, support_user):
        client.force_login(support_user)
        response = client.get(self.CAP_URL)
        assert response.status_code == 200
        data = response.json()
        assert data["scope"] == "support"
        topics = {t["model"] for t in data["topics"]}
        assert "testapp.Order" in topics
        assert "testapp.Payroll" not in topics
        assert data["suggestions"]

    def test_capabilities_denied_without_scope(self, client, django_user_model):
        user = django_user_model.objects.create_user("noscope", password="pw")
        client.force_login(user)
        response = client.get(self.CAP_URL)
        assert response.status_code == 403


class TestManagementCommand:
    def test_one_shot_json(self, capsys, shop_data):
        with mock_llm(
            returns=[
                {"type": "queryset_expr", "value": "Order.objects.count()"},
                "4 orders.",
            ]
        ):
            with pytest.raises(SystemExit) as excinfo:
                call_command("ask_ai", "how many orders?", "--json")
        assert excinfo.value.code == 0
        out = capsys.readouterr().out
        data = json.loads(out)
        assert "4" in data["answer"]

    def test_one_shot_blocked_exit_code(self, capsys, shop_data):
        with mock_llm(returns=[{"type": "queryset_expr", "value": "Order.objects.all().delete()"}]):
            with pytest.raises(SystemExit) as excinfo:
                call_command("ask_ai", "delete orders")
        assert excinfo.value.code == 3

    def test_show_qs(self, capsys, shop_data):
        with mock_llm(
            returns=[
                {"type": "queryset_expr", "value": "Order.objects.count()"},
                "4.",
            ]
        ):
            with pytest.raises(SystemExit) as excinfo:
                call_command("ask_ai", "how many orders?", "--show-qs")
        assert excinfo.value.code == 0
        out = capsys.readouterr().out
        assert "Order.objects.count()" in out

    def test_doctor(self, capsys):
        with pytest.raises(SystemExit) as excinfo:
            call_command("ask_ai", "--doctor")
        assert excinfo.value.code == 0
        out = capsys.readouterr().out
        assert "settings: valid" in out
        assert "schema:" in out

    def test_rediscover(self, capsys):
        with pytest.raises(SystemExit) as excinfo:
            call_command("ask_ai", "--rediscover")
        assert excinfo.value.code == 0


class TestAdminMixin:
    @pytest.fixture
    def admin_with_mixin(self):
        import types

        from django.contrib import admin as dj_admin
        from django.test import override_settings
        from django.urls import path

        from django_ask_ai.surfaces.admin import AskAdminMixin
        from tests.testapp.models import Order

        class OrderAdmin(AskAdminMixin, dj_admin.ModelAdmin):
            pass

        try:
            dj_admin.site.register(Order, OrderAdmin)
            # build a fresh URLconf so admin URLs include the new ModelAdmin
            urlconf = types.ModuleType("tests._admin_urls")
            urlconf.urlpatterns = [path("admin/", dj_admin.site.urls)]
            with override_settings(ROOT_URLCONF=urlconf):
                yield OrderAdmin
        finally:
            dj_admin.site.unregister(Order)

    def test_ask_endpoint_requires_view_permission(
        self, admin_with_mixin, client, django_user_model, shop_data
    ):
        staff = django_user_model.objects.create_user("staffer", password="pw", is_staff=True)
        client.force_login(staff)
        response = client.post("/admin/testapp/order/ask/", {"question": "how many orders?"})
        assert response.status_code == 403

    def test_ask_endpoint_answers_for_superuser(
        self, admin_with_mixin, client, superuser, shop_data
    ):
        client.force_login(superuser)
        with mock_llm(
            returns=[
                {"type": "queryset_expr", "value": "Order.objects.count()"},
                "4 orders.",
            ]
        ):
            response = client.post("/admin/testapp/order/ask/", {"question": "how many orders?"})
        assert response.status_code == 200
        assert "4" in response.json()["answer"]

    def test_ask_about_object(self, admin_with_mixin, client, superuser, shop_data):
        order = shop_data["orders"][0]
        client.force_login(superuser)
        with mock_llm(returns=[{"type": "prose_answer", "value": "Looks fine."}]) as provider:
            response = client.post(
                "/admin/testapp/order/ask/",
                {"question": "what about this order?", "object_id": str(order.pk)},
            )
        assert response.json()["answer"] == "Looks fine."
        _system, prompt = provider.seen_prompts[0]
        assert f"pk={order.pk}" in prompt

    def test_ask_endpoint_empty_question(self, admin_with_mixin, client, superuser, shop_data):
        client.force_login(superuser)
        response = client.post("/admin/testapp/order/ask/", {"question": "   "})
        assert response.json()["blocked"] is True

    def test_explain_endpoint_narrates_record(self, admin_with_mixin, client, superuser, shop_data):
        order = shop_data["orders"][0]
        client.force_login(superuser)
        with mock_llm(returns="This is a paid order for 100.00."):
            response = client.post(
                "/admin/testapp/order/ask-explain/",
                {"object_id": str(order.pk), "question": "explain this"},
            )
        data = response.json()
        assert data["output_type"] == "explain"
        assert data["answer"]

    def test_explain_endpoint_requires_object(self, admin_with_mixin, client, superuser):
        client.force_login(superuser)
        response = client.post("/admin/testapp/order/ask-explain/", {})
        assert response.json()["blocked"] is True

    def test_explain_endpoint_requires_permission(
        self, admin_with_mixin, client, django_user_model, shop_data
    ):
        staff = django_user_model.objects.create_user("staffer2", password="pw", is_staff=True)
        client.force_login(staff)
        order = shop_data["orders"][0]
        response = client.post("/admin/testapp/order/ask-explain/", {"object_id": str(order.pk)})
        assert response.status_code == 403

    def test_changelist_injects_suggestions(self, admin_with_mixin, client, superuser, shop_data):
        client.force_login(superuser)
        response = client.get("/admin/testapp/order/")
        assert response.status_code == 200
        assert response.context["ask_ai_enabled"] is True
        assert response.context["ask_ai_suggestions"]

    def test_changeform_injects_suggestions(self, admin_with_mixin, client, superuser, shop_data):
        order = shop_data["orders"][0]
        client.force_login(superuser)
        response = client.get(f"/admin/testapp/order/{order.pk}/change/")
        assert response.status_code == 200
        assert response.context["ask_ai_object_id"] == str(order.pk)
        assert "ask_ai_explain_url" in response.context
