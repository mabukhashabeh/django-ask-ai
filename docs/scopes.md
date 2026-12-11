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
… by substring), the secret-name list (`SENSITIVE_FIELD_NAMES` matches
`secret`, `api_key`, `session_data`, `salt`, `otp`, `cvv`, `passport`,
`date_of_birth`, … as whole snake_case or camelCase words, so `otp` hides
`otp_secret` but not `footprint`) and per-model `ask_exclude`.
Setting `SENSITIVE_FIELD_NAMES` replaces the default list; `[]` turns it off.

An excluded field is refused wherever the generated expression names it:
lookups, `values()`/`order_by()`, `F()`, aggregates, and the string arguments
of `Coalesce`, `Concat` and `Cast` (which Django reads as field references).
Lookups must be keyword arguments: `(lookup, value)` tuples passed to `Q()`,
`filter()` or `exclude()` are refused, because they would bypass the same
check. Governed metrics (`ASK_CONTEXT["metrics"]`) whose expression names an
excluded field, or whose model is hidden, are not listed to that caller
either (see [business context](business-context.md)).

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

An expression can pass validation and still be rejected by Django when it is
built or run, for example `Concat("status", "total")` over a text and a number
field ("You must set output_field"), or an annotation named like a model
field. Those errors are refused with `AskValidationError`
(`matched_pattern="orm-error"`), audited, and offered to the model for one
repair attempt. Django's "Choices are: ..." field listing is dropped from the
message, because it names fields the scope hides.

## Field usage policies: `condition_only` and `aggregate_only`

Some fields should help answer a question without ever being shown. Two
optional scope keys say how a field may be *used*; like `exclude`, entries
are field names or `relation__field` paths, and the final segment applies on
every model.

```python
"hr_analysts": {
    "schema": ["hr.Employee"],
    "condition_only": ["date_of_birth"],   # "employees born before 1980"
    "aggregate_only": ["salary"],          # "average salary per team"
},
```

| Policy | Allowed | Refused |
| --- | --- | --- |
| `condition_only` | lookups in `filter()`, `exclude()`, `Q()` (and `F()` inside them) | `values`, `values_list`, `order_by`, `only`/`defer`, `annotate`, any aggregate, `latest`/`earliest` |
| `aggregate_only` | `Count`, `Sum`, `Avg`, `StdDev`, `Variance` inside `.aggregate()` | filtering on it, returning it, ordering on it, `annotate` (per-row or per-group sums), `Min`/`Max` (they return one row's real value) |

Both are enforced by the AST validator after generation, so they hold no
matter what the model writes; refusals are audited like any other blocked
expression (`error_class="AskValidationError"`, pattern `condition-only` /
`aggregate-only`). Policy fields are also stripped from every returned row
and record. The model is told the policy in its prompt so it can plan, but
the prompt is not what enforces it.

### Minimum group size

An aggregate over one row is that row's value:
`filter(name="Alice").aggregate(Sum("salary"))` is Alice's salary. So before
a final `.aggregate()` that uses an aggregate-only field runs, django-ask-ai
counts how many non-null values each such aggregate would combine, on the
same row-filtered queryset and honouring the aggregate's own `filter=` and
`distinct=`. If any group has fewer than `min_group_size` values (default
`3`), the question is refused (`AskValidationError`, pattern
`min-group-size`, audited). An empty group is allowed: its aggregate is
`None`. Aggregate-only fields inside any other `.aggregate()` (for example
one nested in a filter value) are refused, because that one would run before
the check.

```python
"hr_analysts": {
    "schema": ["hr.Employee"],
    "aggregate_only": ["salary"],
    "min_group_size": 5,   # 1 turns the check off
},
```

A minimum group size alone does not stop differencing. The sum over a
team and the sum over the same team without one person are both large
groups, and their difference is that person's value.

### Differencing guard (opt-in)

Set `differencing_window` (seconds, default `0` = off) on a scope to compare
each policy aggregate with the ones already released to the same user:

```python
"hr_analysts": {
    "schema": ["hr.Employee"],
    "aggregate_only": ["salary"],
    "min_group_size": 5,
    "differencing_window": 7 * 24 * 3600,   # one week of history
},
```

For every released aggregate over an aggregate-only field, the primary keys
of the rows it combined are stored on that answer's `AskLog` row
(`AskLog.aggregate_groups`; keys only, never values). Before a new one runs,
its rows are compared with the user's earlier groups for the same scope,
model and field inside the window. If the two sets differ by at least one
but fewer than `min_group_size` rows, the question is refused
(`AskValidationError`, pattern `differencing`, audited): "total salary" after
"total salary without Alice" is refused. Asking about the same group again,
or a group that differs by `min_group_size` rows or more, is allowed.
Guarded aggregates are never served from the answer cache, so each one is
checked for the user asking.

It needs `ASK_AI["AUDIT_REQUIRED"] = True` (a configuration error
otherwise): the history lives in `AskLog`, so no answer may be released
without its row. Storage grows with group size: one key per row combined.

Known limits: it compares pairs of answers, so a combination of three or
more answers can still isolate a value; it compares one user's answers, so
several users pooling their results are not detected; two requests that run
at the same moment do not see each other; and only the 200 most recent
earlier answers in the window are compared. Make identifying fields
condition-only and keep `min_group_size` well above 1 for sensitive fields.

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

## Object permissions: which rows (opt-in)

View permissions decide whether a user may read a model at all. Object
permissions decide *which rows*, and most projects already have that logic:
django-guardian grants, a manager method, a `django-rules` predicate written as
a queryset filter. `ASK_AI["OBJECT_PERMISSIONS"]` reuses it instead of
describing it again in a scope:

```python
ASK_AI = {
    # ...
    "OBJECT_PERMISSIONS": {
        "models": ["shop.Customer", "shop.Project"],
        # any callable (user, queryset) -> queryset of the rows the user may see
        "filter": "django_ask_ai.object_permissions.guardian_filter",
    },
}
```

- Every `<Model>.objects` of a listed model, at the root or nested in an
  argument, goes through the filter before it is used. Counts, aggregates
  and rows only see what the filter returns.
- A lookup path that joins into a listed model from another model
  (`Order.objects.filter(customer__country="JO")`,
  `Customer.objects.filter(orders__status="paid")`, `Count("orders")`) is
  refused with `AskValidationError` (pattern `object-permission-join`) and
  audited: a join reads the related rows without going through the filter.
  Only the foreign-key column on the current row is allowed (`customer`,
  `customer__in`, `customer__isnull`, `customer__pk`). Questions about the
  related rows can use a nested queryset,
  `customer__in=Customer.objects.filter(country="JO")`, which is filtered.
- The filter must return a queryset of the model it was given; anything else
  raises `AskConfigError`. Calls without a user are not filtered.
- `guardian_filter` calls django-guardian's `get_objects_for_user` with
  `<app>.view_<model>`; a user with the model-wide permission sees every row.
  Install it with `pip install "django-ask-ai[guardian]"`.
- `django-rules` predicates run on one object at a time and cannot be turned
  into SQL automatically, so write the same rule as a queryset filter and
  point `"filter"` at it.
- `backend_filter` asks your authentication backends instead. Django has no
  standard "which rows may this user see" hook, so a backend opts in by
  defining `filter_queryset(user, perm, queryset)` next to `has_perm`; it is
  called with `perm="<app>.view_<model>"`. A row is visible when any backend
  allows it, as with `has_perm`. Inactive users see no rows, active superusers
  see all rows, and if no backend defines the method the call raises
  `AskConfigError` instead of showing everything:

  ```python
  class ShopBackend:
      def authenticate(self, request, **credentials):
          return None

      def filter_queryset(self, user, perm, queryset):
          if perm == "shop.view_customer":
              return queryset.filter(account_manager=user)
          return queryset.none()

  # settings.py
  AUTHENTICATION_BACKENDS = [
      "django.contrib.auth.backends.ModelBackend",
      "shop.auth.ShopBackend",
  ]
  ASK_AI["OBJECT_PERMISSIONS"] = {
      "models": ["shop.Customer"],
      "filter": "django_ask_ai.object_permissions.backend_filter",
  }
  ```

Limits: the join check follows each lookup path from every root model in the
expression, so a path that is safe for one root but joins into a listed model
from another is refused (fail closed). Object permissions apply to querysets
only; they do not change which models or fields appear in the prompt.

## Agent profiles: less than the user (opt-in)

An agent or MCP client that signs in as a person can read everything that
person can. An agent profile gives it a narrower identity:

```python
ASK_AI["AGENT_PROFILES"] = {
    "orders-bot": {"models": ["shop.Order"], "exclude": ["total"]},
}

ask("how many orders are pending?", user=request.user, agent_profile="orders-bot")
```

- `models` lists app labels (`"shop"`) or model labels (`"shop.Order"`). The
  agent sees the models that are in the profile **and** in the user's scope
  **and** that the user may view. A profile can only remove access: a model it
  lists that the scope hides stays hidden.
- `exclude` adds field names or paths to the scope's excludes, exactly like
  the scope's own `exclude`.
- Superusers are narrowed too, so an admin's agent does not get admin reach.
- The narrowed scope is named `"<scope>+agent:<profile>"`. That name is what
  `AskLog.scope` records, and it keeps cached answers and certified queries of
  the wider scope from being reused for the agent.
- An unknown profile name refuses the call before any LLM request. Profiles
  are validated at startup (names: letters, digits, `-`, `_`, at most 40).

The profile is chosen by your code or server, never by the client: the MCP
tools take it as a server setting (`manage.py ask_mcp --agent-profile`,
`build_server(..., agent_profile=...)`, `build_http_server(..., agent_profile=...)`).

## Resolution order

1. Explicit override (`scope="..."`) — only for trusted calls without a user
   (REPL `--scope`, schedules, `ask_eval`, your code with `user=None`). With a
   signed-in user the override must name the scope that user already has;
   any other name raises `AskScopeError`, so `scope=` can never widen what a
   user sees or drop their row filter. To narrow a user's scope, use an
   agent profile (below).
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
