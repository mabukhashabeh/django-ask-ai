"""End-to-end pipeline with DeterministicProvider across all output types."""

import pytest

import django_ask_ai
from django_ask_ai.models import AskLog
from django_ask_ai.testing import mock_llm

pytestmark = pytest.mark.django_db


class TestQuerysetExpr:
    def test_count_question(self, shop_data):
        from tests.testapp.models import Order

        with mock_llm(
            returns=[
                {"type": "queryset_expr", "value": "Order.objects.count()"},
                "There are 4 orders in total.",
            ]
        ):
            result = Order.objects.ask("how many orders are there?")
        assert not result.blocked
        assert result.answer == "There are 4 orders in total."
        assert result.output_type == "queryset_expr"
        assert result.generated_expression == "Order.objects.count()"
        assert result.payload == 4

    def test_aggregate_question(self, shop_data):
        from tests.testapp.models import Order

        with mock_llm(
            returns=[
                {"type": "queryset_expr", "value": 'Order.objects.aggregate(t=Sum("total"))'},
                "Total is 425.",
            ]
        ):
            result = Order.objects.ask("total order value?")
        assert result.payload == {"t": "425.00"} or result.payload == {"t": "425"}

    def test_return_qs_skips_formatting(self, shop_data):
        from tests.testapp.models import Order

        with mock_llm(
            returns=[{"type": "queryset_expr", "value": 'Order.objects.filter(status="paid")'}]
        ):
            result = Order.objects.ask("paid orders", return_qs=True)
        assert result.queryset is not None
        assert result.queryset.count() == 1
        assert result.answer is None

    def test_dangling_chain_anchored_to_model(self, shop_data):
        # LLMs sometimes emit ".filter(...)" without the root; when a surface
        # anchored a model, the pipeline roots the chain deterministically
        from tests.testapp.models import Order

        with mock_llm(
            returns=[
                {"type": "queryset_expr", "value": '.filter(status="paid").count()'},
                "1 paid order.",
            ]
        ):
            result = Order.objects.ask("how many paid?")
        assert not result.blocked
        assert result.generated_expression == 'Order.objects.filter(status="paid").count()'
        assert result.payload == 1

    def test_dangling_chain_without_anchor_still_blocked(self, shop_data):
        import django_ask_ai as pkg

        with mock_llm(returns=[{"type": "queryset_expr", "value": ".filter(x=1).count()"}] * 2):
            result = pkg.ask("how many?")
        assert result.blocked

    def test_temporal_question_with_unfiltered_query_repaired(self, shop_data):
        # "created today" answered with an all-time count is a silent lie;
        # the pipeline rejects it and the self-repair round fixes the window
        from tests.testapp.models import Order

        with mock_llm(
            returns=[
                {"type": "queryset_expr", "value": "Order.objects.count()"},
                {
                    "type": "queryset_expr",
                    "value": "Order.objects.filter("
                    "created_at__date=timezone.localdate()).count()",
                },
                "0 orders today.",
            ]
        ):
            result = Order.objects.ask("how many orders created today?")
        assert not result.blocked
        assert "localdate" in result.generated_expression

    def test_non_temporal_question_not_gated(self, shop_data):
        from tests.testapp.models import Order

        with mock_llm(
            returns=[
                {"type": "queryset_expr", "value": "Order.objects.count()"},
                "4 orders.",
            ]
        ):
            result = Order.objects.ask("how many orders are there?")
        assert not result.blocked
        assert result.payload == 4

    def test_hostile_expression_blocked_and_audited(self, shop_data):
        from tests.testapp.models import Order

        # read-phrased question so the regex write-intent check does not catch
        # it first: the LLM's hostile expression must reach the AST validator
        with mock_llm(returns=[{"type": "queryset_expr", "value": "Order.objects.all().delete()"}]):
            result = Order.objects.ask("show me every order")
        assert result.blocked
        log = AskLog.objects.latest("created_at")
        assert log.blocked
        assert log.error_class == "AskValidationError"

    def test_max_rows_collapse(self, shop_data):
        from django.test import override_settings

        from tests.testapp.models import Order

        with override_settings(
            ASK_AI={
                "BACKENDS": {"default": {"PROVIDER": "deterministic", "MODEL": "m"}},
                "MAX_ROWS": 2,
            }
        ):
            with mock_llm(
                returns=[
                    {"type": "queryset_expr", "value": "Order.objects.all()"},
                    "More than 2 rows.",
                ]
            ):
                result = Order.objects.ask("show all orders")
        assert result.payload["row_count"] == 4
        assert "collapsed" in result.payload["note"]


class TestOtherOutputTypes:
    def test_prose_answer(self, shop_data):
        # definition questions with ask_business are answered deterministically
        result = django_ask_ai.ask("what is an order?")
        assert result.answer
        assert "stuck" in result.answer.lower() or "order" in result.answer.lower()
        assert result.library_source == "definition"

    def test_prose_answer_non_definition_uses_llm(self, shop_data):
        with mock_llm(returns={"type": "prose_answer", "value": "Orders hold purchases."}):
            result = django_ask_ai.ask("summarize how orders relate to customers")
        assert result.answer == "Orders hold purchases."

    def test_refuse(self, shop_data):
        with mock_llm(returns={"type": "refuse", "value": "Outside your scope."}):
            result = django_ask_ai.ask("orders question but refused")
        assert result.answer == "Outside your scope."
        assert not result.blocked

    def test_schema_lookup(self, shop_data):
        with mock_llm(
            returns={"type": "schema_lookup", "value": "testapp.Order"},
        ):
            result = django_ask_ai.ask("what fields does order have?")
        assert result.payload["model"] == "testapp.Order"
        field_names = {f["name"] for f in result.payload["fields"]}
        assert "status" in field_names
        assert "internal_margin" not in field_names

    def test_schema_lookup_invisible_model_blocked(self, shop_data, support_user):
        with mock_llm(returns={"type": "schema_lookup", "value": "testapp.Payroll"}):
            result = django_ask_ai.ask("describe the order payroll structure", user=support_user)
        assert result.blocked

    def test_migration_check(self, shop_data):
        with mock_llm(
            returns=[
                {"type": "migration_check", "value": "status"},
                "All migrations applied.",
            ]
        ):
            result = django_ask_ai.ask("are order migrations applied?")
        assert result.payload["is_synced"] is True

    def test_code_snippet_allowed_in_default_scope(self, shop_data):
        code = 'Order.objects.filter(status="paid")'
        with mock_llm(returns={"type": "code_snippet", "value": code}):
            result = django_ask_ai.ask("show me code to get paid orders")
        assert result.payload == {"code": code, "display_only": True}

    def test_code_snippet_denied_when_scope_disallows(self, shop_data, support_user):
        with mock_llm(returns={"type": "code_snippet", "value": "1+1"}):
            result = django_ask_ai.ask("write order code for me", user=support_user)
        assert result.blocked

    def test_malformed_json_repaired(self, shop_data):
        from tests.testapp.models import Order

        with mock_llm(
            returns=[
                "sorry here is your answer",  # malformed -> triggers repair
                {"type": "queryset_expr", "value": "Order.objects.count()"},
                "4 orders.",
            ]
        ):
            # phrasing that does not hit the total_orders metric alias
            result = Order.objects.ask("how many order rows exist right now?")
        assert not result.blocked
        assert result.payload == 4

    def test_double_malformed_blocks(self, shop_data):
        from tests.testapp.models import Order

        with mock_llm(returns=["garbage", "more garbage"]):
            result = Order.objects.ask("how many order rows exist right now?")
        assert result.blocked

    def test_validation_failure_repaired_once(self, shop_data):
        from tests.testapp.models import Order

        with mock_llm(
            returns=[
                {"type": "queryset_expr", "value": "Order.objects.all().delete()"},
                {"type": "queryset_expr", "value": "Order.objects.count()"},
                "4 orders.",
            ]
        ) as provider:
            result = Order.objects.ask("how many order rows exist right now?")
        assert not result.blocked
        assert result.payload == 4
        # the repair prompt contained the failed attempt and the error
        _system, repair_prompt = provider.seen_prompts[1]
        assert "delete()" in repair_prompt
        assert "failed validation" in repair_prompt

    def test_repair_failure_still_blocks(self, shop_data):
        from tests.testapp.models import Order

        with mock_llm(
            returns=[
                {"type": "queryset_expr", "value": "Order.objects.all().delete()"},
                {"type": "queryset_expr", "value": "Order.objects.raw('x')"},
            ]
        ):
            result = Order.objects.ask("how many order rows exist right now?")
        assert result.blocked

    def test_app_label_prefix_normalized(self, shop_data):
        from tests.testapp.models import Order

        with mock_llm(
            returns=[
                {"type": "queryset_expr", "value": "testapp.Order.objects.count()"},
                "4 orders.",
            ]
        ):
            result = Order.objects.ask("how many order rows exist right now?")
        assert not result.blocked
        assert result.generated_expression == "Order.objects.count()"

    def test_fenced_multiline_expression_normalized(self, shop_data):
        from tests.testapp.models import Order

        value = "```python\nOrder.objects\n    .filter(status='paid')\n    .count()\n```"
        with mock_llm(returns=[{"type": "queryset_expr", "value": value}, "1."]):
            result = Order.objects.ask("paid count?")
        assert not result.blocked
        assert result.payload == 1


class TestAggregatesOnlyScope:
    def test_rows_collapse_to_count(self, shop_data, django_user_model):
        from django.contrib.auth.models import Group

        from tests.conftest import grant_testapp_view_permissions

        user = django_user_model.objects.create_user("onboard", password="pw")
        group, _ = Group.objects.get_or_create(name="onboarding")
        grant_testapp_view_permissions(group)
        user.groups.add(group)

        with mock_llm(
            returns=[
                {"type": "queryset_expr", "value": "Order.objects.all()[:3]"},
                "There are 3 orders shown.",
            ]
        ):
            result = django_ask_ai.ask("list some orders", user=user)
        assert result.payload == {"row_count": 3, "note": "aggregates-only scope"}


class TestAskAbout:
    def test_instance_context_excludes_pii(self, shop_data):
        order = shop_data["orders"][0]
        with mock_llm(
            returns=[
                {"type": "prose_answer", "value": "This order looks fine."},
            ]
        ) as provider:
            result = order.ask_about("what's wrong with this order?")
        assert result.answer == "This order looks fine."
        _system, user_prompt = provider.seen_prompts[0]
        assert f"pk={order.pk}" in user_prompt
        assert "internal_margin" not in user_prompt


class TestAudit:
    def test_every_question_logged(self, shop_data):
        before = AskLog.objects.count()
        with mock_llm(returns={"type": "prose_answer", "value": "ok"}):
            django_ask_ai.ask("what is an order?")
        assert AskLog.objects.count() == before + 1

    def test_prompts_hashed_not_stored_by_default(self, shop_data):
        with mock_llm(returns={"type": "prose_answer", "value": "ok"}):
            django_ask_ai.ask("what is an order?")
        log = AskLog.objects.latest("created_at")
        assert log.prompt_text == ""
        assert len(log.question_hash) == 64


class TestCache:
    def test_aggregate_cache_hit(self, shop_data):
        from django.test import override_settings

        from tests.testapp.models import Order

        with override_settings(
            ASK_AI={
                "BACKENDS": {"default": {"PROVIDER": "deterministic", "MODEL": "m"}},
                "CACHE_AGGREGATES_S": 300,
            }
        ):
            with mock_llm(returns=["should never be called"]):
                first = Order.objects.ask("how many orders?")
            assert not first.cached
            assert first.library_source == "metric"
            with mock_llm(returns=["should never be called"]):
                second = Order.objects.ask("How Many   ORDERS?")  # normalized match
            assert second.cached
            assert "4" in (second.answer or "")
