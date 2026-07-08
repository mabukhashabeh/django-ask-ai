"""Positive-path validator tests + Hypothesis fuzzing."""

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from django_ask_ai.engine.validator import QuerysetValidator
from django_ask_ai.exceptions import AskValidationError

ALLOWED_PATHS = {
    "status",
    "total",
    "created_at",
    "customer",
    "customer__name",
    "customer__country",
    "name",
    "country",
}


@pytest.fixture
def validator():
    from tests.testapp.models import Customer, Order

    return QuerysetValidator({"Order": Order, "Customer": Customer}, ALLOWED_PATHS)


GOOD_EXPRESSIONS = [
    'Order.objects.filter(status="paid")',
    'Order.objects.filter(status="paid").count()',
    "Order.objects.count()",
    "Order.objects.exists()",
    'Order.objects.exclude(status="cancelled").count()',
    'Order.objects.aggregate(revenue=Sum("total"))',
    'Order.objects.annotate(n=Count("id")).filter(n__gt=1)',
    'Order.objects.values("status").annotate(n=Count("id"))',
    'Order.objects.order_by("-created_at").first()',
    "Order.objects.all()[:10]",
    "Order.objects.all()[0]",
    "Order.objects.filter(created_at__gte=datetime(2026, 1, 1))",
    "Order.objects.filter(created_at__gte=Now() - timedelta(days=7)).count()",
    'Order.objects.filter(customer__country="Jordan").count()',
    'Order.objects.filter(Q(status="paid") | Q(status="shipped"))',
    'Order.objects.filter(total__gt=F("total") - 1)',
    'Order.objects.values_list("status", flat=True).distinct()',
    'Order.objects.annotate(month=TruncMonth("created_at"))'
    '.values("month").annotate(n=Count("id"))',
    "Order.objects.filter(created_at__year=2024)"
    '.annotate(q=ExtractQuarter("created_at")).values("q").annotate(n=Count("id"))',
    "Order.objects.filter(created_at__year=2024)"
    '.annotate(q=TruncQuarter("created_at")).values("q").annotate(n=Count("id"))',
    'Customer.objects.filter(name__icontains="ali").count()',
    "Order.objects.filter(created_at__year=2026).count()",
    'Order.objects.latest("created_at")',
    'Order.objects.earliest("created_at")',
    'Order.objects.filter(status__in=["paid", "shipped"]).count()',
    "Order.objects.filter(customer__isnull=False).count()",
    'Order.objects.aggregate(avg=Avg("total"), mx=Max("total"))',
    # temporal value chains ("created today / last 7 days")
    "Order.objects.filter(created_at__date=date.today()).count()",
    "Order.objects.filter(created_at__date=timezone.localdate()).count()",
    "Order.objects.filter(created_at__gte=timezone.now() - timedelta(days=7)).count()",
    "Order.objects.filter(created_at__date=timezone.now().date()).count()",
    "Order.objects.filter(created_at__gte=datetime.now() - timedelta(hours=24)).count()",
    "Order.objects.filter(created_at__date=timezone.localdate() - timedelta(days=1)).count()",
]


@pytest.mark.security
@pytest.mark.parametrize("expr", GOOD_EXPRESSIONS, ids=lambda e: e[:60])
def test_good_expression_passes(validator, expr):
    validator.validate(expr)


@pytest.mark.security
class TestExecution:
    @pytest.mark.django_db
    def test_execute_count(self, validator):
        assert validator.execute("Order.objects.count()") == 0

    @pytest.mark.django_db
    def test_execute_returns_queryset(self, validator):
        result = validator.execute('Order.objects.filter(status="paid")')
        from django.db.models import QuerySet

        assert isinstance(result, QuerySet)

    def test_namespace_has_no_builtins(self, validator):
        with pytest.raises(AskValidationError):
            validator.execute("open('/etc/passwd')")


@pytest.mark.security
class TestDefensiveBranches:
    """Directly exercise validator guards that earlier gates usually pre-empt."""

    def test_expression_too_long(self, validator):
        long_expr = "Order.objects.filter(status='" + "x" * 4100 + "')"
        with pytest.raises(AskValidationError, match="too long"):
            validator.validate(long_expr)

    def test_underscored_name_in_arg(self, validator):
        with pytest.raises(AskValidationError, match="Underscored name"):
            validator.validate("Order.objects.filter(total=_secret)")

    def test_non_objects_attr_on_model(self, validator):
        with pytest.raises(AskValidationError, match="Only .objects"):
            validator.validate("Order.objects.filter(total=Order.balance)")

    def test_attribute_on_unknown_name(self, validator):
        with pytest.raises(AskValidationError):
            validator.validate("Order.objects.filter(total=Foo.bar)")

    def test_forbidden_qs_method(self, validator):
        with pytest.raises(AskValidationError, match="not allowed"):
            validator.validate("Order.objects.all().iterator()")

    def test_indirect_call_rejected(self, validator):
        with pytest.raises(AskValidationError):
            validator.validate("Order.objects.all()()")

    def test_bytes_constant_rejected(self, validator):
        with pytest.raises(AskValidationError, match="Bytes"):
            validator.validate("Order.objects.filter(status=b'x')")

    def test_slice_step_rejected(self, validator):
        with pytest.raises(AskValidationError, match="step"):
            validator.validate("Order.objects.all()[0:10:2]")

    def test_negative_index_rejected(self, validator):
        with pytest.raises(AskValidationError):
            validator.validate("Order.objects.all()[-1]")

    def test_dynamic_subscript_rejected(self, validator):
        with pytest.raises(AskValidationError):
            validator.validate("Order.objects.all()[Order.objects.count()]")

    def test_starred_kwargs_rejected(self, validator):
        with pytest.raises(AskValidationError):
            validator.validate("Order.objects.filter(**{'status': 'x'})")

    def test_empty_expression(self, validator):
        with pytest.raises(AskValidationError, match="Empty"):
            validator.validate("   ")

    def test_execute_value_rejects_disallowed_node(self, validator):
        with pytest.raises(AskValidationError):
            validator.execute_value("lambda: 1")

    def test_alias_underscore_rejected(self, validator):
        with pytest.raises(AskValidationError):
            validator.validate('Order.objects.annotate(_x=Count("id"))')


@pytest.mark.security
class TestTemporalChains:
    """date.today()/timezone.now() are allowed; everything near them is not."""

    @pytest.mark.django_db
    def test_today_filter_executes(self, validator):
        assert validator.execute("Order.objects.filter(created_at__date=date.today()).count()") == 0

    @pytest.mark.django_db
    def test_timezone_localdate_executes(self, validator):
        expr = "Order.objects.filter(created_at__date=timezone.localdate()).count()"
        assert validator.execute(expr) == 0

    @pytest.mark.django_db
    def test_timezone_now_minus_timedelta_executes(self, validator):
        expr = "Order.objects.filter(created_at__gte=timezone.now() - timedelta(days=7)).count()"
        assert validator.execute(expr) == 0

    def test_today_as_queryset_method_still_blocked(self, validator):
        with pytest.raises(AskValidationError, match="not allowed"):
            validator.validate("Order.objects.all().today()")

    def test_non_temporal_attr_on_temporal_root_blocked(self, validator):
        with pytest.raises(AskValidationError):
            validator.validate("Order.objects.filter(created_at__gte=date.fromtimestamp(0))")

    def test_temporal_attr_chain_cannot_root_at_model(self, validator):
        with pytest.raises(AskValidationError):
            validator.validate("Order.objects.filter(created_at__date=Order.today())")

    def test_deep_attr_walk_off_temporal_blocked(self, validator):
        with pytest.raises(AskValidationError):
            validator.validate("Order.objects.filter(created_at__gte=timezone.now().tzinfo)")


@pytest.mark.security
@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.text(max_size=200))
def test_fuzz_never_crashes_only_validates_or_rejects(expr):
    """Arbitrary text either validates cleanly or raises AskValidationError."""
    from tests.testapp.models import Order

    validator = QuerysetValidator({"Order": Order}, ALLOWED_PATHS)
    try:
        validator.validate(expr)
    except AskValidationError:
        pass


@pytest.mark.security
@settings(max_examples=200, deadline=None)
@given(
    prefix=st.sampled_from(["Order.objects.", "Order.objects.all()."]),
    method=st.sampled_from(["delete()", "update(status='x')", "create()", "raw('x')"]),
)
def test_fuzz_mutations_always_blocked(prefix, method):
    from tests.testapp.models import Order

    validator = QuerysetValidator({"Order": Order}, ALLOWED_PATHS)
    with pytest.raises(AskValidationError):
        validator.validate(prefix + method)
