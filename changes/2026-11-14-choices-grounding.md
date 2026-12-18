Data queries on a `choices` field are executed again instead of being answered
with the field's list of allowed values. Previously any generated
`filter(<field>__in=[...])` or `values("<field>")` was treated as "list the
options", so questions such as revenue for some statuses or counts per status
returned the choices list. Only pure listings (a single-field projection, or an
`__in` filter naming every choice, with no counting, aggregation or grouping)
are answered from `choices` now.
