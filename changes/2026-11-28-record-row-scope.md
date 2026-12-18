`instance.ask_about()` and `explain_record()` now check that the record is
inside the user's row-filtered and object-permission-filtered queryset.
Before, a user in a scope with `row_filter` (for example "own orders only")
or a model listed under `OBJECT_PERMISSIONS` could still have another
user's row described on these surfaces, although `ask()` never returns that
row to them. `explain_record()` now refuses such a record and `ask_about()`
does not render it. Unsaved records and row filters that cannot be applied
to the record's model fail closed. Scopes without a row filter or object
permissions run no extra query.
