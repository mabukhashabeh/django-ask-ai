"""Seed demo data: products, customers, orders, users for every scope."""

import random
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.management.base import BaseCommand
from django.utils import timezone
from shop.models import Customer, Order, OrderLine, Product, Shipment

PRODUCTS = [
    ("Two Scoops of Django", "BOOK-001", "39.99", "18.00", "books"),
    ("Fluent Python", "BOOK-002", "49.99", "24.00", "books"),
    ("Catan", "GAME-001", "44.00", "22.00", "games"),
    ("Wingspan", "GAME-002", "60.00", "31.00", "games"),
    ("Mechanical Keyboard", "GEAR-001", "129.00", "70.00", "gear"),
    ("USB-C Dock", "GEAR-002", "89.00", "41.00", "gear"),
    ("Terraforming Mars", "GAME-003", "70.00", "36.00", "games"),
    ("Django 5 By Example", "BOOK-003", "54.99", "27.00", "books"),
]

CUSTOMERS = [
    ("Alice Haddad", "alice@example.com", "Jordan"),
    ("Bob Younes", "bob@example.com", "Egypt"),
    ("Carla Silva", "carla@example.com", "Brazil"),
    ("Deniz Kaya", "deniz@example.com", "Turkey"),
    ("Emma Novak", "emma@example.com", "Czechia"),
    ("Farid Osman", "farid@example.com", "Jordan"),
]


class Command(BaseCommand):
    help = "Populate the demo database with shop data and demo users."

    def handle(self, *args, **options):
        random.seed(42)

        products = [
            Product.objects.get_or_create(
                sku=sku,
                defaults={
                    "name": name,
                    "price": Decimal(price),
                    "cost": Decimal(cost),
                    "category": category,
                    "stock": random.randint(2, 60),
                },
            )[0]
            for name, sku, price, cost, category in PRODUCTS
        ]

        # demo users, one per scope
        for username, group_name, is_super in [
            ("admin", None, True),
            ("sana_support", "support", False),
            ("maya_manager", "managers", False),
            ("alice", "customers", False),
        ]:
            user, created = User.objects.get_or_create(
                username=username,
                defaults={"is_superuser": is_super, "is_staff": is_super},
            )
            if created:
                user.set_password("demo1234")
                user.save()
            if group_name:
                group, _ = Group.objects.get_or_create(name=group_name)
                user.groups.add(group)

        alice_user = User.objects.get(username="alice")

        customers = []
        for index, (name, email, country) in enumerate(CUSTOMERS):
            customer, _ = Customer.objects.get_or_create(
                email=email,
                defaults={
                    "name": name,
                    "phone": f"+962-79-000-{1000 + index}",
                    "country": country,
                    "user": alice_user if name.startswith("Alice") else None,
                },
            )
            customers.append(customer)

        if Order.objects.exists():
            self.stdout.write(self.style.SUCCESS("Demo data already seeded."))
            return

        now = timezone.now()
        statuses = ["pending", "paid", "paid", "shipped", "delivered", "cancelled"]
        for _ in range(60):
            customer = random.choice(customers)
            status = random.choice(statuses)
            placed = now - timedelta(days=random.randint(0, 90), hours=random.randint(0, 23))
            order = Order.objects.create(customer=customer, status=status, total=0)
            Order.objects.filter(pk=order.pk).update(placed_at=placed)

            total = Decimal("0")
            for product in random.sample(products, k=random.randint(1, 3)):
                quantity = random.randint(1, 3)
                OrderLine.objects.create(
                    order=order,
                    product=product,
                    quantity=quantity,
                    unit_price=product.price,
                )
                total += product.price * quantity
            Order.objects.filter(pk=order.pk).update(total=total)

            if status in ("shipped", "delivered"):
                shipped = placed + timedelta(days=1)
                Shipment.objects.create(
                    order=order,
                    carrier=random.choice(["DHL", "Aramex", "FedEx"]),
                    tracking_number=f"TRK{order.pk:06d}",
                    shipped_at=shipped,
                    delivered_at=shipped + timedelta(days=3) if status == "delivered" else None,
                )

        self.stdout.write(
            self.style.SUCCESS(
                "Seeded 8 products, 6 customers, 60 orders.\n"
                "Users (password demo1234): admin (superuser), sana_support (support), "
                "maya_manager (managers), alice (customers)."
            )
        )
