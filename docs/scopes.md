# Scopes — who can see what

A **scope** is the security contract for a group of users. Scopes are named
after Django Groups: put a user in the `support` Group and the `support`
scope applies automatically on every surface (API, widget, admin panel).

```python
ASK_AI["SCOPES"] = {
    # developers / superusers — full visibility, code answers allowed
    "default": {"schema": "__all__", "data": "full", "code_answers": True},

    # support team
    "support": {
        "schema": ["shop.Order", "shop.Shipment", "shop.Customer"],
        "exclude": ["customer__email", "customer__phone"],
        "description": "Order and shipping questions, no contact details.",
    },

    # managers — metrics only, never row-level data
    "managers": {"schema": ["shop"], "data": "aggregates_only"},

    # end customers — only their own rows
    "customers": {
        "schema": ["shop.Order", "shop.Shipment"],
        "row_filter": "shop.scopes.own_orders_only",
    },
}
```

## The four controls

### `schema` — which models exist

`"__all__"`, or a list of `"app_label"` / `"app_label.ModelName"` strings.
Everything else is *nonexistent* to this scope: not in the LLM context, not
in the validator's allowlist, not mentioned in refusal messages. Relations
pointing at invisible models are stripped too — `Customer.user` disappears
if `auth.User` isn't in the scope.

### `exclude` — field-level removal

Plain field names or `relation__field` paths. Combined with the built-in
PII heuristics (`PII_FIELD_NAMES` matches `email`, `phone`, `ssn`, `token`,
… by substring) and per-model `ask_exclude`.

### `data` — full vs aggregates_only

`aggregates_only` scopes get counts, sums, and averages; anything that would
return rows is collapsed to a count. Ideal for dashboards and manager roles.

### `row_filter` — row-level security

A callable (or dotted path to one) receiving the requesting user and
returning a `Q` object, a filter dict, or `None` (meaning: no rows).

```python
# shop/scopes.py
def own_orders_only(user):
    if not user.is_authenticated:
        return None
    return {"customer__user": user}
```

The filter wraps the queryset **before** any terminal method runs — a
generated `Order.objects.count()` becomes
`Order.objects.filter(customer__user=user).count()` at execution time.

Django cannot filter a combined queryset, so under a scope with a
`row_filter` a generated `union()` is refused with `AskValidationError`
(`matched_pattern="union-row-filter"`) and audited like any other block.
Scopes without a `row_filter` can still use `union()`.

## Django view permissions (on by default)

By default (`ASK_AI["REQUIRE_VIEW_PERMISSION"] = True`) django-ask-ai also
requires Django's `<app_label>.view_<model_name>` permission (`user.has_perm`) for every model a
generated query touches: the root model, any queryset nested in an argument,
and every model reached through a relation hop (`customer__country` touches
`Customer`). A missing permission refuses the question with
`AskPermissionError` (a subclass of `AskScopeError`) naming the models; the
refusal is recorded in `AskLog`. Superusers pass; calls without a user
(trusted in-process code) are not checked.

The same setting also filters what is shown before any query exists: models
the user cannot view are left out of the scope's visible index, so their
names, fields and relations never reach the LLM prompt, the capabilities
payload (`topics`, suggestions) or a routing error. A user who can view none
of the scope's models is refused at routing, before the LLM is called.

**Upgrading from 0.1.x:** the setting used to be off. Give each scope's Group
the view permissions its users need (Django admin → Groups, or
`group.permissions.add(...)`), or keep the old behaviour with
`ASK_AI["REQUIRE_VIEW_PERMISSION"] = False`.

## Resolution order

1. Explicit override (`scope="..."`) — only trusted surfaces (REPL, your code).
2. The Group name that matches a configured scope, for authenticated users.
3. `default` for superusers.
4. Anyone else: `AskScopeError` — access is opt-in, never accidental.

A user whose Groups match **more than one** scope is refused with
`AskScopeError` unless `ASK_AI["SCOPE_PRIORITY"]` decides. List scope names
highest priority first; the earliest listed match wins:

```python
ASK_AI["SCOPE_PRIORITY"] = ["support", "customers"]
```

Every name must be a configured scope (checked at startup). Matches that are
not listed never win over a listed one, and if no match is listed the
request is refused rather than guessed.

Requests through the API and widget always derive the scope from
`request.user`; a `scope` key in the payload is ignored.

## Group → scope cookbook (copy-paste)

Scopes are named after Django Groups. Create the Group, put users in it, done.

```python
# settings.py
ASK_AI = {
    "BACKENDS": {
        "default": {
            "PROVIDER": "ollama",
            "MODEL": "llama3.1",
            "BASE_URL": "http://localhost:11434",
        },
    },
    "SCOPES": {
        "default": {"schema": "__all__", "data": "full", "code_answers": True},
        "support": {
            "schema": ["shop.Order", "shop.Shipment", "shop.Customer"],
            "exclude": ["customer__email", "customer__phone"],
            "description": "Orders & shipping, no contact PII.",
        },
        "managers": {
            "schema": ["shop"],
            "data": "aggregates_only",
            "description": "Counts and sums only — never raw rows.",
        },
        "customers": {
            "schema": ["shop.Order", "shop.Shipment"],
            "row_filter": "shop.scopes.own_orders_only",
            "description": "End users see only their own orders.",
        },
    },
}
```

```python
# shop/scopes.py
def own_orders_only(user):
    if not user.is_authenticated:
        return None
    return {"customer__user": user}
```

```console
# shell — map Groups once
python manage.py shell <<'PY'
from django.contrib.auth.models import Group, User
for name in ("support", "managers", "customers"):
    Group.objects.get_or_create(name=name)
u = User.objects.get(username="alice")
u.groups.add(Group.objects.get(name="support"))
PY
python manage.py ask_ai --doctor
```

Checklist:

1. Scope name **equals** Group name (`support` ↔ Group `support`).
2. Superusers fall back to `default` if they have no matching Group.
3. Users with **no** matching Group cannot ask (opt-in).
4. Open **Ask AI → Capabilities** in admin (or `GET /ask/capabilities/`) to see
   what the current user can ask.
