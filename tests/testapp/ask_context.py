ASK_CONTEXT = {
    "glossary": {
        "revenue": "testapp.Order",
        "client": "customer",
        "stuck order": "an order paid >48h ago with no shipment",
    },
    "rules": [
        "Fiscal year starts in April.",
        "Cancelled orders are excluded from revenue.",
    ],
    "metrics": {
        "total_orders": {
            "description": "Total number of orders",
            "expression": "Order.objects.count()",
            "aliases": [
                "total orders",
                "how many orders",
                "number of orders",
                "order count",
            ],
            "model": "testapp.Order",
        },
        "revenue": {
            "description": "Sum of paid + shipped order totals",
            "expression": (
                'Order.objects.filter(status__in=["paid", "shipped"])' '.aggregate(v=Sum("total"))'
            ),
            "aliases": ["revenue", "sales", "إيرادات"],
            "model": "testapp.Order",
        },
        "paid_order_count": {
            "description": "Number of paid orders",
            "expression": 'Order.objects.filter(status="paid").count()',
            "aliases": ["paid order count", "number of paid orders"],
            "model": "testapp.Order",
        },
        "cancelled_order_count": {
            "description": "Number of cancelled orders",
            "expression": 'Order.objects.filter(status="cancelled").count()',
            "aliases": [
                "cancelled orders",
                "how many cancelled",
                "how many orders are cancelled",
                "number of cancelled orders",
            ],
            "model": "testapp.Order",
        },
    },
}
