"""Business vocabulary the LLM should understand for this shop."""

ASK_CONTEXT = {
    "glossary": {
        "revenue": "shop.Order",
        "sales": "shop.Order",
        "client": "customer",
        "inventory": "shop.Product",
        "delivery": "shop.Shipment",
    },
    "rules": [
        "Revenue only counts orders with status paid, shipped, or delivered.",
        "The fiscal year starts in April.",
        "Low stock means fewer than 10 units.",
    ],
    "metrics": {
        "revenue": {
            "description": "Sum of paid + shipped + delivered order totals",
            "expression": (
                'Order.objects.filter(status__in=["paid", "shipped", "delivered"])'
                '.aggregate(v=Sum("total"))'
            ),
            "aliases": ["revenue", "sales"],
            # scope the chip to the Order admin page (also inferred from the
            # expression, shown here for documentation)
            "model": "shop.Order",
        },
        "low_stock_products": {
            "description": "Products with fewer than 10 units in stock",
            "expression": "Product.objects.filter(stock__lt=10).count()",
            "aliases": ["low stock", "low stock products", "products low on stock"],
            "model": "shop.Product",
        },
    },
}
