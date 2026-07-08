"""Row-filter callables used by test scopes."""


def own_orders(user):
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    return {"customer__user": user}
