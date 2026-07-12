"""Demo shop models — a realistic small e-commerce schema."""

from django.conf import settings
from django.db import models

from django_ask_ai import AskMixin


class Customer(AskMixin, models.Model):
    """A person who buys from the shop."""

    name = models.CharField(max_length=120)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=32, blank=True)
    country = models.CharField(max_length=64, help_text="Shipping country")
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    created_at = models.DateTimeField(auto_now_add=True)

    ask_business = "One customer per email. Country determines VAT treatment."

    def __str__(self):
        return self.name


class Product(AskMixin, models.Model):
    """Something we sell."""

    name = models.CharField(max_length=200)
    sku = models.CharField(max_length=32, unique=True)
    price = models.DecimalField(max_digits=8, decimal_places=2)
    cost = models.DecimalField(max_digits=8, decimal_places=2, help_text="Our purchase cost")
    stock = models.PositiveIntegerField(default=0)
    category = models.CharField(
        max_length=32,
        choices=[("books", "Books"), ("games", "Games"), ("gear", "Gear")],
    )

    ask_exclude = ["cost"]  # margin data is internal
    ask_business = "A product is low-stock when stock < 10."

    def __str__(self):
        return self.name


class Order(AskMixin, models.Model):
    """A customer's purchase, made of one or more lines."""

    STATUS = [
        ("pending", "Pending"),
        ("paid", "Paid"),
        ("shipped", "Shipped"),
        ("delivered", "Delivered"),
        ("cancelled", "Cancelled"),
    ]

    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="orders")
    status = models.CharField(max_length=16, choices=STATUS, default="pending")
    total = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    placed_at = models.DateTimeField(auto_now_add=True)

    ask_business = (
        "Revenue = sum of totals of orders that are paid, shipped, or delivered. "
        "An order is 'stuck' if paid more than 48 hours ago with no shipment."
    )

    def __str__(self):
        return f"Order #{self.pk} ({self.status})"


class OrderLine(AskMixin, models.Model):
    """One product within an order."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="lines")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="lines")
    quantity = models.PositiveIntegerField(default=1)
    unit_price = models.DecimalField(max_digits=8, decimal_places=2)

    def __str__(self):
        return f"{self.quantity} x {self.product}"


class Shipment(AskMixin, models.Model):
    """Physical delivery of an order."""

    order = models.OneToOneField(Order, on_delete=models.CASCADE, related_name="shipment")
    carrier = models.CharField(max_length=64)
    tracking_number = models.CharField(max_length=64, blank=True)
    shipped_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"Shipment for order #{self.order_id}"
