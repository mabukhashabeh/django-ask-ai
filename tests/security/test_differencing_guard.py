"""Differencing guard for aggregate-only fields.

A minimum group size stops one query from aggregating a single person's
value, but not two: the sum over all orders minus the sum over all orders
except one is that one order's total, and both groups are large. With a
scope's ``differencing_window`` set, the rows combined by each released
policy aggregate are stored on the user's AskLog row, and a new aggregate is
refused when its rows differ from one released to the same user (same scope,
model and field, inside the window) by fewer than ``min_group_size`` rows.

shop_data has four orders: totals 100 (paid), 50 (pending), 200 (shipped),
75 (cancelled).
"""

import copy
from datetime import timedelta

import pytest
from django.conf import settings
from django.test import override_settings
from django.utils import timezone

from django_ask_ai.conf import ask_settings
from django_ask_ai.exceptions import AskConfigError

pytestmark = [pytest.mark.security, pytest.mark.django_db]

ALL = "Order.objects.aggregate(s=Sum('total'))"
ALL_BUT_PAID = "Order.objects.exclude(status='paid').aggregate(s=Sum('total'))"


def _cfg(audit_required=True, **scope_extra):
    cfg = copy.deepcopy(settings.ASK_AI)
    cfg["AUDIT"] = True
    cfg["AUDIT_REQUIRED"] = audit_required
    cfg["SCOPES"]["default"] = {
        **cfg["SCOPES"]["default"],
        "aggregate_only": ["total"],
        **scope_extra,
    }
    return cfg


GUARDED = {"differencing_window": 3600}


def _ask(expr, user, question):
    from django_ask_ai.testing import mock_llm
    from tests.testapp.models import Order

    with mock_llm(returns=[{"type": "queryset_expr", "value": expr}]):
        return Order.objects.ask(question, user=user)


# -- the attack ------------------------------------------------------------------


def test_without_window_the_difference_attack_still_works(superuser, shop_data):
    # documents the gap the guard closes; default behaviour is unchanged
    with override_settings(ASK_AI=_cfg(audit_required=False)):
        first = _ask(ALL, superuser, "total of all orders")
        second = _ask(ALL_BUT_PAID, superuser, "total of orders that are not paid")
    assert not first.blocked and not second.blocked
    assert float(first.payload["s"]) - float(second.payload["s"]) == 100.0


def test_difference_of_one_row_is_refused_and_audited(superuser, shop_data):
    from django_ask_ai.models import AskLog

    with override_settings(ASK_AI=_cfg(**GUARDED)):
        first = _ask(ALL, superuser, "total of all orders")
        second = _ask(ALL_BUT_PAID, superuser, "total of orders that are not paid")
    assert not first.blocked, first.answer
    assert second.blocked
    assert second.payload is None
    assert "325" not in (second.answer or "")
    log = AskLog.objects.get(pk=second.audit_id)
    assert log.blocked
    assert log.error_class == "AskValidationError"
    assert "earlier answer" in log.error_detail
    assert log.aggregate_groups is None  # a refusal is not history


def test_order_of_the_two_questions_does_not_matter(superuser, shop_data):
    with override_settings(ASK_AI=_cfg(**GUARDED)):
        first = _ask(ALL_BUT_PAID, superuser, "total of orders that are not paid")
        second = _ask(ALL, superuser, "total of all orders")
    assert not first.blocked, first.answer
    assert second.blocked


# -- what stays allowed ------------------------------------------------------------


def test_asking_the_same_group_again_is_allowed(superuser, shop_data):
    with override_settings(ASK_AI=_cfg(**GUARDED)):
        _ask(ALL, superuser, "total of all orders")
        again = _ask(ALL, superuser, "sum of every order total")
    assert not again.blocked, again.answer


def test_difference_of_at_least_min_group_size_is_allowed(superuser, shop_data):
    two_rows = "Order.objects.filter(status__in=['shipped', 'cancelled']).aggregate(s=Sum('total'))"
    with override_settings(ASK_AI=_cfg(min_group_size=2, **GUARDED)):
        _ask(ALL, superuser, "total of all orders")
        second = _ask(two_rows, superuser, "total of shipped and cancelled orders")
    assert not second.blocked, second.answer


def test_history_outside_the_window_is_ignored(superuser, shop_data):
    from django_ask_ai.models import AskLog

    with override_settings(ASK_AI=_cfg(**GUARDED)):
        first = _ask(ALL, superuser, "total of all orders")
        AskLog.objects.filter(pk=first.audit_id).update(
            created_at=timezone.now() - timedelta(seconds=7200)
        )
        second = _ask(ALL_BUT_PAID, superuser, "total of orders that are not paid")
    assert not second.blocked, second.answer


def test_another_users_history_is_not_used(superuser, django_user_model, shop_data):
    other = django_user_model.objects.create_superuser("admin2", password="pw")
    with override_settings(ASK_AI=_cfg(**GUARDED)):
        _ask(ALL, superuser, "total of all orders")
        second = _ask(ALL_BUT_PAID, other, "total of orders that are not paid")
    assert not second.blocked, second.answer


# -- what is stored ----------------------------------------------------------------


def test_released_groups_are_stored_as_primary_keys_only(superuser, shop_data):
    from django_ask_ai.models import AskLog
    from tests.testapp.models import Order

    with override_settings(ASK_AI=_cfg(**GUARDED)):
        result = _ask(ALL, superuser, "total of all orders")
    log = AskLog.objects.get(pk=result.audit_id)
    expected = sorted(str(pk) for pk in Order.objects.values_list("pk", flat=True))
    assert log.aggregate_groups == [{"model": "testapp.order", "field": "total", "keys": expected}]
    assert "aggregate_groups" not in result.to_public_dict()


def test_nothing_is_stored_when_the_guard_is_off(superuser, shop_data):
    from django_ask_ai.models import AskLog

    with override_settings(ASK_AI=_cfg(audit_required=False)):
        result = _ask(ALL, superuser, "total of all orders")
    assert AskLog.objects.get(pk=result.audit_id).aggregate_groups is None


# -- configuration -----------------------------------------------------------------


@pytest.mark.parametrize("value", [-1, "3600", 1.5, True])
def test_window_must_be_a_non_negative_integer(value):
    with (
        override_settings(ASK_AI=_cfg(differencing_window=value)),
        pytest.raises(AskConfigError, match="differencing_window"),
    ):
        ask_settings.validate()


def test_window_needs_audit_required():
    with (
        override_settings(ASK_AI=_cfg(audit_required=False, **GUARDED)),
        pytest.raises(AskConfigError, match="AUDIT_REQUIRED"),
    ):
        ask_settings.validate()


def test_window_zero_is_off_and_valid():
    with override_settings(ASK_AI=_cfg(audit_required=False, differencing_window=0)):
        ask_settings.validate()


def test_a_cached_answer_cannot_skip_the_guard(superuser, django_user_model, shop_data):
    # answers are cached per scope and question; a guarded aggregate must not be,
    # or the second user would get it without the differencing check
    from django_ask_ai.testing import mock_llm
    from tests.testapp.models import Order

    other = django_user_model.objects.create_superuser("admin2", password="pw")
    cfg = _cfg(**GUARDED)
    cfg["CACHE_AGGREGATES_S"] = 300
    with override_settings(ASK_AI=cfg):
        _ask(ALL_BUT_PAID, other, "total of orders that are not paid")
        _ask(ALL, superuser, "total of all orders")
        with mock_llm(returns=[{"type": "queryset_expr", "value": ALL_BUT_PAID}]):
            second = Order.objects.ask("total of orders that are not paid", user=superuser)
    assert not second.cached
    assert second.blocked
