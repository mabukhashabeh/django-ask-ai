# FAQ

**Can it modify my data?**
No. There is no allowlisted write method, the execution namespace has no
builtins, and a 150+ entry hostile corpus in CI keeps it that way. See the
[security model](security-model.md).

**Does the LLM see my rows?**
Not to generate queries. To *phrase* answers it sees aggregates or a capped,
PII-stripped sample. `instance.ask_about()` is the one explicit exception —
that record's non-excluded values are shared, per call, on purpose.

**Does it need OpenAI?**
No. The default is a local Ollama model; ten providers are supported and
none is mandatory.

**What does a question cost?**
With Ollama: nothing. With cloud providers: roughly the size of your
question plus ~1-6k context tokens (budget-capped) — cents per hundred
questions with small models. `AskLog` records exact token counts.

**Will it slow my database?**
Queries are cost-gated before execution, time-boxed during it, and capped in
rows after it. Point `DATABASE_ALIAS` at a replica for full isolation.

**What about non-English questions?**
Questions are answered in the language they were asked, subject to your
model's abilities. Routing is Unicode-aware.

**Django versions?** 4.2 through 6.0, Python 3.10–3.13.

**How is this different from “text-to-SQL” tools?**
It emits Django ORM (validated against your actual scoped schema), not SQL;
it answers project questions (URLs, migrations, structure) too; scopes,
audit, and product surfaces are built in. Full comparison:
[market positioning](market.md).

**The model keeps generating invalid expressions.**
The pipeline auto-repairs once (feeding the error back). If a model
consistently struggles, try a stronger translate backend via
`ROUTING["translate"]` — and check `AskLog.error_detail` to see what it
attempted.
