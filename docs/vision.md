# Vision: taking django-ask-ai to the next level

Deep product research (July 2026). This document answers three questions:

1. What does the 2026 market tell us about where to invest?
2. What products can be built **on top of** the existing engine — especially
   for non-technical people — that no one else ships out of the box?
3. How do we stay cheap (tokens), safe (production), and project-agnostic
   while doing it?

It ends with a sample production brief any adopter can reuse.

---

## 1. What the 2026 market says

The "chat with your data" space matured — and mostly failed — in a very
instructive way:

- **The benchmark cliff.** Modern agents hit ~91% on academic text-to-SQL
  benchmarks (Spider 1.0) but only ~21% on enterprise-realistic tasks
  (Spider 2.0). Real schemas, ambiguous business terms, and noisy metadata
  break naive schema-dump-to-LLM systems.
- **Context beats model size.** A controlled study (arXiv:2311.07509) showed
  GPT-4 answering 16% of questions correctly over a raw schema and **54%**
  over the same schema with governed business context. Same model — only
  the context changed.
- **The systems that work all converge on the same shape.** Production
  systems reaching 70–85% reliability: expose a *small curated surface*
  (not the whole warehouse), route questions through *predefined metrics*,
  validate generation before execution, govern cost, and **evaluate on
  their own data** — not on leaderboards.
- **Silent error is the most expensive failure mode.** A plausible-looking
  wrong answer is worse than a refusal. Trust infrastructure (audit,
  provenance, showing the generated query) is what gets governance teams
  to say yes.

`django-ask-ai` already embodies this architecture: LLM as translator,
AST-validated ORM (never SQL, never execution), scopes as the curated
surface, deterministic metadata grounding, guardrails, and audit. The
market has now *proven* this is the right shape. The next level is not a
better engine — it is **products on top of the engine**, and driving token
cost toward zero as usage grows.

The Django-specific competitors (django-ai-command, django-ai-lens,
django-admin-ai-search, django-dynamic-query) remain thin wrappers:
schema dump → LLM → execute, with at most a "safe mode" flag. None have
scopes, audit, guardrails, metadata grounding, multilingual handling, or
multiple product surfaces. The moat is real; the window is open.

---

## 2. The strategic insight: questions become assets

Every feature below flows from one idea:

> **A question asked once through the LLM should become a deterministic,
> zero-token, certified asset forever after.**

Today the pipeline treats every ask as ephemeral: question → LLM →
validated queryset → answer → audit log. The next level treats the
*output* — the validated queryset expression — as the durable product.
This is how the "semantic layer" that enterprise systems bolt on top
(dbt, Cube, metric stores) can instead **emerge bottom-up from usage**,
inside Django, with zero extra infrastructure.

This single idea drives the flagship features:

### 2.1 Certified Questions (the question library)

- When a question produces a correct answer, a human with permission
  clicks "certify" (admin action or API call).
- The *validated expression* + scope + question text (and embedding or
  normalized token set) are stored as a `CertifiedQuestion`.
- Future asks are matched against the library first (lexical, then
  optional embedding similarity). A match **replays the frozen queryset
  with zero LLM tokens** and is labeled "certified" in the answer.
- Certified questions are browsable: non-technical users get a menu of
  "questions this project can answer" — discoverability without typing.
- Drift protection: a system check flags certified questions whose
  referenced fields/models no longer exist after a migration.

Why it matters: token cost *decreases* as adoption grows; answers become
governed and consistent (the "revenue means X" problem is solved once);
and the library doubles as the project's living business glossary.

### 2.2 The evaluation harness (`manage.py ask_eval`)

The #1 lesson from production text-to-SQL: **evaluate on your own data.**
Ship a management command that:

- Runs a YAML suite of (question, expected expression or expected value)
  pairs against the configured provider.
- Reports accuracy, refusal rate, token spend, and latency per question.
- Runs with `mock_llm` in CI and a real provider before deploys.
- Certified questions are auto-added as regression cases.

This is what turns "we tried AI and it was flaky" into "our suite scores
92% on our schema and we gate deploys on it." No Django package ships
this. It is also the honest slide in the conference talk.

### 2.3 Ask analytics: the demand signal nobody mines

The `AskLog` is a goldmine that reframes the package for product
managers:

- **Top unanswered / refused questions** = the dashboard your team never
  built, the missing index, the missing glossary term.
- **Top askers per scope** = who to interview about data needs.
- **Questions that hit the cost guardrail** = tables needing an index or
  a pre-aggregated rollup.

Ship a small admin dashboard (`AskLog` rollups, no LLM needed) titled
"What your organization is trying to learn." That phrase alone sells the
package to non-technical leadership.

---

## 3. Products for non-technical people

Pain-point-first. Each maps to a persona and stays project-agnostic.

### 3.1 Support agent: "Explain this record"

Pain: a support agent stares at an order/ticket/account page in admin
and reconstructs the story by clicking through ten related objects.

Feature: a button on every admin change page (via `AskAdminMixin`):
**"Explain this record."** Deterministically assemble the object's field
values, related-object counts, and recent timeline (auto-detected
`DateTimeField`s) — then one LLM call narrates it in the user's
language. Scope rules still apply; PII stripping still applies.

Token profile: context is one record's metadata, not the schema — tiny,
cacheable, and the assembly is deterministic.

### 3.2 Manager: the daily digest that writes itself

Pain: managers ask the same 5 questions every Monday; someone runs
queries and pastes numbers into Slack.

Feature: extend the existing schedules surface into **narrated digests**:
a set of certified questions runs on a beat schedule (zero LLM tokens
for the data), then one LLM call writes the narrative ("Order volume up
12% week-over-week; cancellations flat"). Delivered to Slack/email/webhook.

### 3.3 The anomaly sentinel

Pain: nobody notices the refund spike until finance does.

Feature: certified questions marked "watched" get periodic snapshots
(a tiny `MetricSnapshot` table). Deviation detection is **pure math**
(z-score / percent-change thresholds — no LLM). Only when a threshold
trips does the LLM write one alert sentence, in the configured language.
"Refunds today are 3.4× the 30-day average (214 vs ~63)."

This is an observability product for *business* data, priced at
approximately zero tokens per day.

### 3.4 End-user embedded assistant (the SaaS story)

Pain: every SaaS built on Django is being asked "add AI to the product"
and every team is terrified of leaking tenant data.

Feature: the widget surface + a scope whose row filter binds to
`request.user` (or tenant FK) = **your end users ask about their own
data only.** "Add a safe AI assistant to your product in an afternoon,
without a vector DB, without a data pipeline, without leaking a single
foreign row." This is the single biggest adoption driver: it turns the
package from an internal tool into a feature of the host product.

### 3.5 New-hire onboarding buddy

Pain: a new PM or engineer spends weeks learning what models exist, what
domain terms mean, which URL does what.

Feature: already 80% built (project-context answers: URLs, migrations,
commands, admin registry, glossary). Productize it: a dedicated
"onboarding" scope with schema-only visibility (zero row access), a
suggested-questions list generated from introspection, and a docs page
titled "Day one: ask the project."

### 3.6 Chat-platform surfaces (meet users where they live)

Non-technical users live in Slack/Teams/WhatsApp, not in Django admin.
Ship a generic inbound-webhook surface (signed request → ask pipeline →
formatted reply) with a thin Slack slash-command reference
implementation. Groups map to Slack user IDs via a small linking table.
The engine is untouched; it is only a new surface.

---

## 4. "Never come to mind" features

Ideas that fall out of the architecture but nobody in this space ships:

1. **The "Why?" button.** After any aggregate answer, offer one-click
   deterministic drill-downs — breakdown by each `choices` field, by
   month on each date field — generated from schema introspection, not
   the LLM. Zero tokens, instant, and it answers the *actual* follow-up
   question every human has.
2. **Data-quality Q&A.** Introspection knows every nullable FK, unique
   constraint, and date field. Auto-generate a suggested-questions pack:
   "orders with no customer," "duplicate emails," "records not updated
   in 90 days." A data-hygiene product with no LLM in the loop.
3. **Human-gated answers.** For sensitive scopes, answers enter an
   approval queue; a reviewer sees question + generated queryset + result
   and approves/redacts before the requester sees it. "Human is the last
   gate" as a literal workflow — this is what regulated industries need.
4. **Compliance export.** One command produces an audit report: who
   asked what, which models/fields were touched, what was refused, token
   spend. Maps directly to ISO 27001 / SOC 2 / PDPL evidence requests.
   (PDPL and similar regimes matter wherever personal data is regulated.)
5. **MCP server surface.** Expose the ask pipeline as a Model Context
   Protocol tool. Every developer's editor agent (Cursor, Claude,
   Copilot) can then query *any* Django project safely — scoped,
   validated, audited — instead of being handed a raw DB connection.
   This rides the biggest 2026 developer-tools wave for free.
6. **Cost showback per group.** Token/cost accounting already exists in
   the audit log; roll it up per Django Group with optional monthly
   budgets ("support scope: $12.40 this month, budget $50"). Finance
   teams approve tools they can meter.
7. **Migration-aware answer invalidation.** Post-migrate signal
   invalidates cached and certified answers touching changed models —
   answer drift (the silent killer in conversational BI) handled
   natively, because we live inside Django and *see* migrations.
8. **Chart-ready answers.** When a queryset returns group-by pairs,
   emit a chart payload alongside prose; the widget renders it. Table
   stakes for the demo, near-zero engineering cost.

---

## 5. Using AI wisely: the token-economics doctrine

The doctrine: **spend tokens on translation once; never on repetition.**

| Layer | Mechanism | Token cost |
|---|---|---|
| Certified replay | Library match → frozen queryset | **0** |
| Semantic cache | Normalized-question / embedding match on `AskCache` | **0** |
| Metadata grounding | Definitions, choices, URLs answered from `_meta` | **0** |
| Deterministic products | Anomaly math, drill-downs, data-quality packs | **0** |
| Lexical router | Tier-1 schema only for routed models | small |
| Fresh translation | Full pipeline, tiered context | bounded |
| Narration | One short call over computed numbers | tiny |

Additional levers to implement:

- **Model splitting:** a small/cheap model (or local Ollama) for routing,
  language detection, and rewrites; the strong model only for fresh
  queryset generation. Providers abstraction already supports this —
  make it a documented, default-on routing policy.
- **Answer-language rewrite short-circuit:** skip the rewrite call when
  scripts already match (done) and when the answer is numeric-only.
- **Embeddings optional, never required:** semantic matching degrades
  gracefully to normalized lexical matching so the zero-dependency,
  offline-first promise holds.

The pitch line: *"most mature deployments of this package see their
cost-per-question fall over time, because every certified answer makes
the next one free."* No competitor can say that.

---

## 6. Project-agnostic, always

The package is a generic Django app. It must plug into *any* project
without domain hardcoding:

- Host vocabulary lives only in the host: `ask_context.py` (glossary,
  rules, metrics), `ask_business` on models, and `CONTEXT_DOCS`.
- Pain found while integrating somewhere (scale, replicas, Arabic,
  compliance) is generalized into package capabilities, then verified on
  that host — never committed as host-specific terms inside the package.
- Each adopter keeps *their own* `ask_eval` suite in *their* repo; the
  package ships only the runner.

---

## 7. Sample production brief (any adopter)

Reuse and rename for your org:

- **What it is:** staff ask questions in plain language from Django
  admin; the LLM only *translates* to a validated, read-only ORM query;
  it never sees rows, never writes, never executes.
- **Safety posture:** read-replica only (`DATABASE_ALIAS`), EXPLAIN cost
  gate + statement timeout + row caps, scope-filtered schema, PII field
  exclusion, full audit trail of every question/query/cost.
- **Pilot proposal:** one scope (e.g., support), read replica, local or
  regional LLM endpoint, monthly token budget cap, 4-week pilot,
  success = accuracy on a host-owned eval suite ≥ target, zero
  guardrail breaches, measurable support-time reduction.
- **Compliance:** audit export for evidence requests; no data leaves the
  VPC if the provider is self-hosted (Ollama/vLLM).
- **What you get back:** certified questions + host metrics become your
  governed metric layer; ask analytics show what the org is trying to learn.

---

## 8. Sequenced roadmap

| Phase | Ships | Why first |
|---|---|---|
| **1 — Trust** | `ask_eval` harness; certified questions + replay; drift check; host **metrics** | **Shipped** — unlocks production approvals |
| **2 — Non-technical reach** | "Explain this record"; ask-analytics dashboard; chart payloads; suggested questions | **Shipped (core)**; narrated digests remain next |
| **3 — Zero-token products** | Anomaly sentinel; "Why?" drill-downs; data-quality packs | **Shipped (core)** |
| **4 — Distribution** | Slack surface; MCP server; end-user widget scope recipe; compliance export | Adoption multipliers |

Phase 1 is the prerequisite for everything else: certification creates
the asset, evaluation creates the trust, and both back production approval.
