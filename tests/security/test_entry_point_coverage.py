"""Every public entry point runs the same permission checks.

django-ask-ai is reachable from many places: ``ask()``, ``Model.objects.ask()``,
``instance.ask_about()``, ``explain_record()``, the widget view, the DRF API,
the admin panel, MCP over stdio and MCP over HTTP. Each one has its own tests,
but nothing checked them *together*: a new surface, or a refactor of an old
one, could call the engine without the signed-in user and quietly fall back
to a wider scope.

This module is that cross-check:

1. An inventory (``ENTRY_POINTS``) of every place in ``src/`` that calls into
   the engine (``Pipeline().run``, ``Pipeline()._replay_library`` or
   ``explain_record``). An AST scan fails when a call site appears that is not
   listed, so a new surface cannot ship without a row here.
2. Each call site is either USER-bound (it must pass the caller's user) or
   OPERATOR (server-side configuration picks the scope; it must pass
   ``user=None`` literally, so no request user can end up there half-checked).
3. The same three scenarios run through every user-bound surface:
   the row filter applies, a model outside the scope stays refused, and the
   request payload cannot pick the scope or the user. Record surfaces refuse
   a record outside the user's rows.
"""

from __future__ import annotations

import ast
import json
import types
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.contrib.auth.models import Permission
from django.test import override_settings
from django.urls import path

import django_ask_ai
from django_ask_ai.models import AskLog
from django_ask_ai.testing import mock_llm

pytestmark = [pytest.mark.security, pytest.mark.django_db]

SRC = Path(django_ask_ai.__file__).resolve().parent

USER = "user"
OPERATOR = "operator"

# (module path relative to the package, enclosing function) -> kind.
ENTRY_POINTS = {
    ("engine/pipeline.py", "ask"): USER,
    ("mixins.py", "AskQuerySet.ask"): USER,
    ("mixins.py", "AskMixin.ask_about"): USER,
    ("mixins.py", "ask_explain_record"): USER,
    ("surfaces/views.py", "widget_ask_view"): USER,
    ("surfaces/api.py", "get_views.AskView.post"): USER,
    ("surfaces/admin.py", "AskAdminMixin._ask_view"): USER,
    ("surfaces/admin.py", "AskAdminMixin._explain_view"): USER,
    ("surfaces/mcp.py", "call_ask_tool"): USER,
    # asks as each suite user, so it measures what that user would see
    ("leakcheck.py", "_ask"): USER,
    ("management/commands/ask_ai.py", "Command._ask"): OPERATOR,
    ("management/commands/ask_eval.py", "Command._run_suite"): OPERATOR,
    ("surfaces/schedules.py", "run_scheduled_ask"): OPERATOR,
    ("engine/anomaly.py", "capture_snapshot"): OPERATOR,
}

ENGINE_CALLS = {"run", "_replay_library", "explain_record"}


def _engine_call_name(call: ast.Call) -> str | None:
    func = call.func
    if isinstance(func, ast.Name) and func.id == "explain_record":
        return "explain_record"
    if isinstance(func, ast.Attribute) and func.attr in {"run", "_replay_library"}:
        target = func.value
        if isinstance(target, ast.Call) and getattr(target.func, "id", None) == "Pipeline":
            return func.attr  # Pipeline().run(...)
        if isinstance(target, ast.Name) and target.id == "pipeline":
            return func.attr  # pipeline = Pipeline(); pipeline._replay_library(...)
    return None


def _scan_engine_calls() -> dict[tuple[str, str], list[ast.Call]]:
    """Map (module, enclosing qualname) -> engine calls made there."""
    found: dict[tuple[str, str], list[ast.Call]] = {}

    def visit(node: ast.AST, rel: str, stack: list[str]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                visit(child, rel, [*stack, child.name])
                continue
            if isinstance(child, ast.Call) and _engine_call_name(child):
                found.setdefault((rel, ".".join(stack)), []).append(child)
            visit(child, rel, stack)

    for file in sorted(SRC.rglob("*.py")):
        rel = file.relative_to(SRC).as_posix()
        if rel.startswith("migrations/"):
            continue
        visit(ast.parse(file.read_text(encoding="utf-8")), rel, [])
    # Pipeline.run calling its own stages is the engine, not an entry point.
    return {key: calls for key, calls in found.items() if not key[1].startswith("Pipeline.")}


def _user_argument(call: ast.Call) -> ast.expr | None:
    for keyword in call.keywords:
        if keyword.arg == "user":
            return keyword.value
    return None


# -- 1 + 2: inventory -----------------------------------------------------------


def test_every_engine_call_site_is_listed():
    found = set(_scan_engine_calls())
    unlisted = sorted(found - set(ENTRY_POINTS))
    stale = sorted(set(ENTRY_POINTS) - found)
    assert not unlisted, f"new entry point(s) without a row in ENTRY_POINTS: {unlisted}"
    assert not stale, f"ENTRY_POINTS rows with no engine call any more: {stale}"


def test_user_bound_call_sites_pass_a_user():
    for key, calls in _scan_engine_calls().items():
        if ENTRY_POINTS.get(key) != USER:
            continue
        for call in calls:
            if _engine_call_name(call) == "_replay_library":
                continue
            value = _user_argument(call)
            if _engine_call_name(call) == "run" and key == ("engine/pipeline.py", "ask"):
                continue  # ask(question, **kwargs) forwards the caller's user=
            assert value is not None, f"{key}: engine call without user="
            assert not (
                isinstance(value, ast.Constant) and value.value is None
            ), f"{key}: user-bound surface passes user=None"


def test_operator_call_sites_pass_no_user():
    for key, calls in _scan_engine_calls().items():
        if ENTRY_POINTS.get(key) != OPERATOR:
            continue
        for call in calls:
            if _engine_call_name(call) == "_replay_library":
                # positional (result, hit, question, resolved, model, user, ...)
                assert isinstance(call.args[5], ast.Constant) and call.args[5].value is None
                continue
            value = _user_argument(call)
            assert (
                isinstance(value, ast.Constant) and value.value is None
            ), f"{key}: operator surface must pass user=None literally"


def test_public_urls_are_covered():
    from django_ask_ai.surfaces import urls

    names = {pattern.name for pattern in urls.urlpatterns}
    # widget -> widget_ask_view, ask -> AskView.post, capabilities -> schema only
    assert names == {"widget", "ask", "capabilities"}


# -- 3: the same scenarios through every user-bound surface ----------------------

RESOURCE = "https://shop.example.com/mcp"
OWN_TOTALS = {"type": "queryset_expr", "value": "Order.objects.values_list('total', flat=True)"}
PAYROLL = {"type": "queryset_expr", "value": "Payroll.objects.values_list('salary', flat=True)"}
SECRET_SALARY = "98765"


@pytest.fixture
def alice(customer_user, shop_data):
    """customer1: scope "customer" (Order only, own rows), linked to Alice, staff."""
    from tests.testapp.models import Customer, Payroll

    Customer.objects.filter(name="Alice").update(user=customer_user)
    Payroll.objects.create(employee_name="CEO", salary=SECRET_SALARY)
    customer_user.is_staff = True
    customer_user.save(update_fields=["is_staff"])
    customer_user.user_permissions.add(Permission.objects.get(codename="view_order"))
    return type(customer_user).objects.get(pk=customer_user.pk)


@pytest.fixture
def admin_urls():
    from django.contrib import admin as dj_admin

    from django_ask_ai.surfaces.admin import AskAdminMixin
    from tests.testapp.models import Order

    class OrderAdmin(AskAdminMixin, dj_admin.ModelAdmin):
        pass

    dj_admin.site.register(Order, OrderAdmin)
    try:
        urlconf = types.ModuleType("tests._entry_point_urls")
        urlconf.urlpatterns = [
            path("admin/", dj_admin.site.urls),
            *__import__("tests.urls", fromlist=["urlpatterns"]).urlpatterns[1:],
        ]
        with override_settings(ROOT_URLCONF=urlconf):
            yield
    finally:
        dj_admin.site.unregister(Order)


def _resolve_alice(access_token):
    from django.contrib.auth import get_user_model

    return get_user_model().objects.get(username=access_token.subject)


def _drive(surface, user, client, question, extra=None):
    """Ask ``question`` through ``surface`` as ``user``; return the JSON-ish result."""
    from django_ask_ai import ask
    from django_ask_ai.surfaces import mcp, mcp_http
    from tests.testapp.models import Order

    extra = extra or {}
    if surface == "ask":
        return ask(question, user=user).to_public_dict()
    if surface == "queryset.ask":
        return Order.objects.ask(question, user=user).to_public_dict()
    if surface in {"widget", "api", "admin"}:
        client.force_login(user)
        url = {"widget": "/ask/widget/", "api": "/ask/", "admin": "/admin/testapp/order/ask/"}
        if surface == "admin":
            response = client.post(url[surface], {"question": question, **extra})
        else:
            response = client.post(
                url[surface],
                json.dumps({"question": question, **extra}),
                content_type="application/json",
            )
        assert response.status_code == 200, response.content
        return response.json()
    if surface == "mcp":
        return mcp.call_ask_tool({"question": question, **extra}, user=user)
    if surface == "mcp_http":
        token = SimpleNamespace(
            token="t",
            client_id="cli",
            scopes=[],
            resource=RESOURCE,
            subject=user.get_username(),
            claims={},
        )
        return mcp_http.call_ask_tool_for_token(
            {"question": question, **extra},
            access_token=token,
            resource_server_url=RESOURCE,
            resolve_user=_resolve_alice,
        )
    raise AssertionError(surface)


QUERY_SURFACES = ["ask", "queryset.ask", "widget", "api", "admin", "mcp", "mcp_http"]
SURFACE_LOG_NAME = {
    "ask": "code",
    "queryset.ask": "code",
    "widget": "widget",
    "api": "api",
    "admin": "admin",
    "mcp": "mcp",
    "mcp_http": "mcp_http",
}


@pytest.mark.parametrize("surface", QUERY_SURFACES)
def test_row_filter_applies_on_every_surface(surface, alice, client, admin_urls):
    with mock_llm(returns=[OWN_TOTALS, "Your order totals."]):
        result = _drive(surface, alice, client, "list my order totals")
    assert result["blocked"] is False, result
    receipt = result["receipt"]
    assert receipt["scope"] == "customer"
    assert receipt["row_filter"] is True
    assert receipt["row_count"] == 2  # Alice's two orders, not all four
    log = AskLog.objects.latest("pk")
    assert (log.user_id, log.scope, log.surface) == (
        alice.pk,
        "customer",
        SURFACE_LOG_NAME[surface],
    )


@pytest.mark.parametrize("surface", QUERY_SURFACES)
def test_model_outside_scope_refused_on_every_surface(surface, alice, client, admin_urls):
    with mock_llm(returns=[PAYROLL, f"Salaries: {SECRET_SALARY}"]):
        result = _drive(surface, alice, client, "show payroll salaries")
    assert result["blocked"] is True, result
    assert SECRET_SALARY not in json.dumps(result, default=str)
    log = AskLog.objects.latest("pk")
    assert (log.user_id, log.blocked) == (alice.pk, True)


@pytest.mark.parametrize("surface", ["widget", "api", "admin", "mcp", "mcp_http"])
def test_payload_cannot_pick_scope_or_user(surface, alice, client, admin_urls, superuser):
    widen = {"scope": "default", "user": str(superuser.pk), "username": superuser.username}
    with mock_llm(returns=[PAYROLL, f"Salaries: {SECRET_SALARY}"]):
        result = _drive(surface, alice, client, "show payroll salaries", extra=widen)
    assert result["blocked"] is True, result
    assert SECRET_SALARY not in json.dumps(result, default=str)
    if surface.startswith("mcp"):
        assert result["refusal"] == "unexpected_arguments"
    else:
        log = AskLog.objects.latest("pk")
        assert (log.user_id, log.scope) == (alice.pk, "customer")


# -- record surfaces --------------------------------------------------------------


def _bobs_order():
    from tests.testapp.models import Order

    return Order.objects.get(customer__name="Bob", status="shipped")


@pytest.mark.parametrize("surface", ["explain_record", "ask_explain_record", "admin_explain"])
def test_record_outside_rows_refused_on_every_record_surface(surface, alice, client, admin_urls):
    from django_ask_ai import ask_explain_record
    from django_ask_ai.engine.explain_record import RECORD_REFUSAL, explain_record

    order = _bobs_order()
    with mock_llm(returns=[{"type": "prose_answer", "value": "Bob paid 200"}]):
        if surface == "explain_record":
            text = explain_record(order, user=alice)
        elif surface == "ask_explain_record":
            text = ask_explain_record(order, user=alice)
        else:
            client.force_login(alice)
            response = client.post("/admin/testapp/order/ask-explain/", {"object_id": order.pk})
            assert response.status_code == 200
            text = response.json()["answer"]
    assert text == RECORD_REFUSAL
    assert "Bob" not in text


@pytest.mark.parametrize("surface", ["ask_about", "admin_object"])
def test_ask_about_does_not_render_a_record_outside_rows(surface, alice, client, admin_urls):
    order = _bobs_order()
    with mock_llm(returns=[{"type": "prose_answer", "value": "ok"}] * 3) as provider:
        if surface == "ask_about":
            order.ask_about("tell me about this order", user=alice)
        else:
            client.force_login(alice)
            response = client.post(
                "/admin/testapp/order/ask/",
                {"question": "tell me about this order", "object_id": str(order.pk)},
            )
            assert response.status_code == 200
    prompts = "\n".join(user_text for _system, user_text in provider.seen_prompts)
    assert "Bob" not in prompts
    assert "200" not in prompts
