from django.conf import settings
from django.db import models

from django_ask_ai import AskMixin


class Customer(AskMixin, models.Model):
    """A person who buys from the shop."""

    name = models.CharField(max_length=100)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=32, blank=True)
    internal_note = models.TextField(blank=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )

    ask_exclude = ["internal_note"]
    ask_business = "Customers are deduplicated by email at signup."

    def __str__(self) -> str:
        return self.name


class Product(AskMixin, models.Model):
    """Something we sell."""

    name = models.CharField(max_length=100)
    price = models.DecimalField(max_digits=10, decimal_places=2)
    cost_price = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    active = models.BooleanField(default=True)

    ask_exclude = ["cost_price"]

    def __str__(self) -> str:
        return self.name


class Order(AskMixin, models.Model):
    """A customer purchase; the demo's main model."""

    class Status(models.TextChoices):
        PENDING = "pending"
        PAID = "paid"
        SHIPPED = "shipped"
        CANCELLED = "cancelled"

    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="orders")
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        help_text="Order lifecycle state; 'pending' means unpaid.",
    )
    total = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    ask_business = "An order is 'stuck' when pending for more than 48 hours."

    def __str__(self) -> str:
        return f"Order #{self.pk}"


class OrderItem(AskMixin, models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(Product, on_delete=models.CASCADE)
    quantity = models.PositiveIntegerField(default=1)


class Shipment(AskMixin, models.Model):
    """Physical delivery of one order."""

    order = models.OneToOneField(Order, on_delete=models.CASCADE, related_name="shipment")
    carrier = models.CharField(max_length=50, blank=True)
    delivered = models.BooleanField(default=False)


class Payroll(AskMixin, models.Model):
    """Sensitive HR data — invisible to the support scope in tests."""

    employee_name = models.CharField(max_length=100)
    salary = models.DecimalField(max_digits=12, decimal_places=2)
