Data answers now carry an answer receipt (`AskResult.receipt`, and `receipt`
in `to_public_dict()`): the model, filters, time window, grouping,
aggregation, ordering, limit, scope, row count and any assumptions the
pipeline added, read from the validated query with `ast`. It lets the person
asking see which reading of an ambiguous question was answered.
