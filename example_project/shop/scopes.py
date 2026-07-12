"""Row filters used by the demo scopes."""


def own_orders_only(user):
    """Customers see only orders belonging to their Customer record."""
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    return {"customer__user": user}
