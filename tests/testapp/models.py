"""Blog + shop fixture models used across the test suite."""

from django.conf import settings
from django.db import models

from django_ask_ai import AskMixin


class Customer(AskMixin, models.Model):
    """A person who buys from the shop."""

    name = models.CharField(max_length=100)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=32, blank=True)
    ssn = models.CharField(max_length=16, blank=True)
    country = models.CharField(max_length=64, blank=True, help_text="ISO country name")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    created_at = models.DateTimeField(auto_now_add=True)

    ask_business = "Customers are unique per email; country drives tax rules."

    def __str__(self):
        return self.name


class Order(AskMixin, models.Model):
    """A purchase made by a customer."""

    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("paid", "Paid"),
        ("shipped", "Shipped"),
        ("cancelled", "Cancelled"),
    ]

    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="orders")
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default="pending")
    total = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    internal_margin = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    ask_exclude = ["internal_margin"]
    ask_business = "An order is 'stuck' if paid for more than 48h without a shipment."

    def __str__(self):
        return f"Order {self.pk} ({self.status})"


class Shipment(AskMixin, models.Model):
    """Physical delivery of an order."""

    order = models.OneToOneField(Order, on_delete=models.CASCADE, related_name="shipment")
    carrier = models.CharField(max_length=64)
    tracking_number = models.CharField(max_length=64, blank=True)
    shipped_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"Shipment for order {self.order_id}"


class Payroll(AskMixin, models.Model):
    """Employee salary records — must never leak outside default scope."""

    employee_name = models.CharField(max_length=100)
    salary = models.DecimalField(max_digits=10, decimal_places=2)
    iban = models.CharField(max_length=34, blank=True)

    def __str__(self):
        return self.employee_name


class Post(AskMixin, models.Model):
    """A blog post."""

    title = models.CharField(max_length=200)
    body = models.TextField(blank=True)
    author = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="posts")
    tags = models.ManyToManyField("Tag", blank=True, related_name="posts")
    published_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return self.title


class Tag(AskMixin, models.Model):
    """A label attached to posts."""

    name = models.CharField(max_length=50, unique=True)

    def __str__(self):
        return self.name
