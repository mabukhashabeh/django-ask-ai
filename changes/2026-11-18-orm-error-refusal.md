Expressions that passed validation but were rejected by Django at build or run
time (`Concat`/`Coalesce` over mixed field types, an annotation named like a
model field) escaped `ask()` as a raw `FieldError` or `ValueError`: an
unhandled exception with no `AskLog` row. They are now refused with
`AskValidationError` (`matched_pattern="orm-error"`), audited, and given one
repair attempt. Django's "Choices are: ..." field listing is dropped from the
message so hidden field names never reach the model, the user or the log.
