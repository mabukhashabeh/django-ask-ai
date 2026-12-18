"""Object-permission filters used by tests (ASK_AI["OBJECT_PERMISSIONS"]["filter"])."""


def own_customers(user, queryset):
    """A user may see only the Customer rows linked to their account."""
    return queryset.filter(user=user)


def not_a_queryset(user, queryset):
    """Broken filter: returns a list instead of a queryset."""
    return list(queryset)
