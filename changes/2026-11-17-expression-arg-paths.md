Excluded and PII fields could still be read through expression arguments:
`Coalesce("email", "name")`, `Concat(...)` and `Cast(...)` take plain strings
as field references, and `Q(("email__startswith", "a"))` or
`filter(("email__startswith", "a"))` passed a lookup as a tuple. The validator
now checks those string arguments against the scope's field allowlist (and the
condition-only / aggregate-only policies), and refuses tuple lookups with
`matched_pattern="tuple-lookup"`. Both refusals are audited like other blocked
expressions.
