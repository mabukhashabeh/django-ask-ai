"""Hidden and nonexistent names are refused identically.

If asking for a hidden field produced a different refusal than asking for a
field that does not exist, a user could map the hidden schema by probing
("is there a salary column?"). The validator answers both with the same
"Lookup path ... is outside your scope." message, the user sees the same
plain refusal, and the same text goes back to the model in the repair round.

This suite pins that behaviour for every way a name can be hidden: model
``ask_exclude``, PII / sensitive-name heuristics, scope ``exclude``, missing
``view_<model>`` permission on a related model, and a whole hidden model.
Each case is compared with a made-up name in the same position, after the
two names are replaced by a placeholder.
"""

import json

import pytest

from django_ask_ai.models import AskLog
from django_ask_ai.testing import mock_llm

pytestmark = [pytest.mark.security, pytest.mark.django_db]

# (hidden expression, nonexistent twin, hidden name, made-up name)
PAIRS = {
    "model ask_exclude": (
        'Order.objects.values("internal_margin")',
        'Order.objects.values("discount_rate")',
        "internal_margin",
        "discount_rate",
    ),
    "ask_exclude in filter": (
        "Order.objects.filter(internal_margin__gt=1).count()",
        "Order.objects.filter(discount_rate__gt=1).count()",
        "internal_margin",
        "discount_rate",
    ),
    "ask_exclude in aggregate": (
        'Order.objects.aggregate(x=Sum("internal_margin"))',
        'Order.objects.aggregate(x=Sum("discount_rate"))',
        "internal_margin",
        "discount_rate",
    ),
    "ask_exclude in order_by": (
        'Order.objects.order_by("internal_margin").values("id")',
        'Order.objects.order_by("discount_rate").values("id")',
        "internal_margin",
        "discount_rate",
    ),
    "ask_exclude in F()": (
        'Order.objects.filter(total__gt=F("internal_margin")).count()',
        'Order.objects.filter(total__gt=F("discount_rate")).count()',
        "internal_margin",
        "discount_rate",
    ),
    "PII across a relation": (
        'Order.objects.values("customer__ssn")',
        'Order.objects.values("customer__shoe_size")',
        "customer__ssn",
        "customer__shoe_size",
    ),
    "scope exclude across a relation": (
        'Order.objects.values("customer__phone")',
        'Order.objects.values("customer__shoe_size")',
        "customer__phone",
        "customer__shoe_size",
    ),
    "hidden model": (
        "Payroll.objects.count()",
        "Invoice.objects.count()",
        "Payroll",
        "Invoice",
    ),
}

VIEW_PERMISSION_PAIRS = {
    "relation to a model without view permission": (
        'Order.objects.values("customer__name")',
        'Order.objects.values("buyer__name")',
        "customer",
        "buyer",
    ),
    "reverse relation to a model without view permission": (
        'Order.objects.filter(shipment__carrier="DHL").count()',
        'Order.objects.filter(parcel__carrier="DHL").count()',
        "shipment",
        "parcel",
    ),
}


def _observed(expr, user):
    """Everything the caller and the model can see about one refused ask()."""
    from tests.testapp.models import Order

    with mock_llm(returns=[{"type": "queryset_expr", "value": expr}] * 3) as provider:
        result = Order.objects.ask("show me the data", user=user)
    public = result.to_public_dict()
    for volatile in ("audit_id", "duration_ms", "latency_ms"):
        public.pop(volatile, None)
    log = AskLog.objects.get(pk=result.audit_id)
    repair = [
        user_text.split("Your previous attempt", 1)[-1]
        for _s, user_text in provider.seen_prompts[1:]
    ]
    return {
        "public": public,
        "calls": len(provider.seen_prompts),
        "repair": repair,
        "log": [log.blocked, log.error_class, log.error_detail],
    }


def _same_after_masking(hidden, missing, hidden_name, missing_name):
    a = json.dumps(hidden, sort_keys=True, default=str).replace(hidden_name, "<NAME>")
    b = json.dumps(missing, sort_keys=True, default=str).replace(missing_name, "<NAME>")
    return a, b


@pytest.mark.parametrize("who", ["support_user", "customer_user"])
@pytest.mark.parametrize("case", list(PAIRS))
def test_hidden_and_nonexistent_refused_identically(case, who, request, shop_data):
    user = request.getfixturevalue(who)
    hidden_expr, missing_expr, hidden_name, missing_name = PAIRS[case]
    hidden = _observed(hidden_expr, user)
    missing = _observed(missing_expr, user)
    assert hidden["public"]["blocked"] is True
    a, b = _same_after_masking(hidden, missing, hidden_name, missing_name)
    assert a == b


@pytest.mark.parametrize("case", list(VIEW_PERMISSION_PAIRS))
def test_view_permission_hidden_and_nonexistent_refused_identically(
    case, django_user_model, shop_data
):
    from django.contrib.auth.models import Group, Permission

    user = django_user_model.objects.create_user("orders_only", password="pw")
    group, _ = Group.objects.get_or_create(name="support")
    group.permissions.add(
        Permission.objects.get(content_type__app_label="testapp", codename="view_order")
    )
    user.groups.add(group)
    hidden_expr, missing_expr, hidden_name, missing_name = VIEW_PERMISSION_PAIRS[case]
    hidden = _observed(hidden_expr, user)
    missing = _observed(missing_expr, user)
    assert hidden["public"]["blocked"] is True
    a, b = _same_after_masking(hidden, missing, hidden_name, missing_name)
    assert a == b


def test_refusal_message_names_neither_reason_nor_alternatives(support_user, shop_data):
    hidden = _observed('Order.objects.values("internal_margin")', support_user)
    message = hidden["public"]["answer"]
    for word in ("internal_margin", "excluded", "hidden", "PII", "permission"):
        assert word not in message
