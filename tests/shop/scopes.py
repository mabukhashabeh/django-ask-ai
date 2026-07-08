from django.db.models import Q


def own_orders(user, model):
    """Row filter: customers only ever see their own orders/shipments."""
    if model._meta.label == "shop.Order":
        return Q(customer__user=user)
    return Q(order__customer__user=user)
