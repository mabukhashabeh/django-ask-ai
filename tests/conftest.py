import pytest


@pytest.fixture(autouse=True)
def _reset_ask_state():
    """Keep provider/router/settings caches isolated between tests."""
    from django.core.cache import caches

    from django_ask_ai.conf import ask_settings
    from django_ask_ai.context.providers import reset_providers
    from django_ask_ai.providers.router import reset_router_state

    ask_settings.reload()
    reset_providers()
    reset_router_state()
    caches[ask_settings.CACHE_ALIAS].clear()
    yield
    ask_settings.reload()
    reset_providers()
    reset_router_state()
    caches[ask_settings.CACHE_ALIAS].clear()


def grant_testapp_view_permissions(group):
    """Give a Group view_<model> on every testapp model.

    ASK_AI["REQUIRE_VIEW_PERMISSION"] is on by default, so scoped test users
    need Django view permissions like users in a real project would.
    """
    from django.contrib.auth.models import Permission

    group.permissions.add(
        *Permission.objects.filter(
            content_type__app_label="testapp", codename__startswith="view_"
        )
    )


@pytest.fixture
def support_user(django_user_model):
    from django.contrib.auth.models import Group

    user = django_user_model.objects.create_user("support1", password="pw")
    group, _ = Group.objects.get_or_create(name="support")
    grant_testapp_view_permissions(group)
    user.groups.add(group)
    return user


@pytest.fixture
def customer_user(django_user_model):
    from django.contrib.auth.models import Group

    user = django_user_model.objects.create_user("customer1", password="pw")
    group, _ = Group.objects.get_or_create(name="customer")
    grant_testapp_view_permissions(group)
    user.groups.add(group)
    return user


@pytest.fixture
def superuser(django_user_model):
    return django_user_model.objects.create_superuser("admin1", password="pw")


@pytest.fixture
def shop_data():
    from tests.testapp.models import Customer, Order, Shipment

    alice = Customer.objects.create(
        name="Alice", email="alice@example.com", phone="123", country="Jordan"
    )
    bob = Customer.objects.create(name="Bob", email="bob@example.com", phone="456", country="Egypt")
    orders = [
        Order.objects.create(customer=alice, status="paid", total=100),
        Order.objects.create(customer=alice, status="pending", total=50),
        Order.objects.create(customer=bob, status="shipped", total=200),
        Order.objects.create(customer=bob, status="cancelled", total=75),
    ]
    Shipment.objects.create(order=orders[2], carrier="DHL", tracking_number="T123")
    return {"customers": [alice, bob], "orders": orders}
