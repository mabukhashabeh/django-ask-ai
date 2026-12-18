`instance.ask_about()` and `explain_record()` no longer show relations to
models the user's scope cannot see. Before, a foreign key was rendered with
the related object's `str()` (for example `customer = <Customer: Bob>` for a
user without `view_customer`), a value the same user is refused through
`ask()`. Reverse relation counts to hidden models are dropped too, a record
of a hidden model is not described, and `explain_record()` now refuses when
the user's scope cannot be resolved instead of showing the record without
scope excludes. A new security suite pins that hidden and nonexistent field
and model names are refused identically.
