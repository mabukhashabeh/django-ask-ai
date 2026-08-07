# Market positioning

Research summary (August 2026) of tools adjacent to `django-ask-ai`, and what
makes this package’s combination unique enough to ship — and to demo with
confidence.

## Package name

**Ship as `django-ask-ai`.** The name is unused on PyPI (checked Aug 2026),
matches `AskMixin` / `AskAdminMixin`, and reads clearly for installers.

| Candidate | Verdict |
|---|---|
| **django-ask-ai** (current) | **Keep** — clear, available, aligns with API |
| django-asklens | Taken (alpha competitor) — avoid |
| django-ai-lens | Taken — avoid |
| django-askorm / askorm | Clever but opaque for newcomers |
| django-safe-ask | Emphasizes security; weaker “product” feel |
| django-nlq | Generic; crowded NLQ acronym space |

Rename only if a trademark conflict appears; not required for excellence.

## Direct Django / NL competitors (2025–2026)

| Package | Approach | Where django-ask-ai races ahead |
|---|---|---|
| **django-ai-lens** | NL → ORM via Gemini; charts | Gemini-locked; no Group scopes / certified metrics / multi-provider / admin mixin story |
| **django-dynamic-query** | NL → ORM (OpenAI/Ollama); schema index cmd | Validation lighter; no product surfaces (widget/API/eval/watch); Chromadb-heavy |
| **django-asklens** (alpha) | Catalog + Pydantic `QueryPlan` → ORM | Strong safety cousin — we match “no SQL” and add **Groups scopes**, zero-token **metrics/certify**, structure/knowledge intents, admin plug-and-play |
| **django-admin-ai-search** | Admin search box → ORM JSON | Admin-only search; host must write generator; no scopes/audit/metrics product layer |
| **django-yoloquery** | PoC OpenAI → ORM JSON | Explicit PoC; no scopes/product layer |
| **django-ai-command** | LangChain; admin floating chat + CLI | Every ask burns LLM; global chat not model-anchored; LangChain weight |
| **django-admin-agent** | Agent drives admin UI (ASGI) | UI automation agent — different product; heavy stack |
| **django-db-chat-widget** | NL → **SQL** via SQLAlchemy | Bypasses ORM/permissions; SQL surface we deliberately refuse |

## Broader landscape

| Tool | Gaps relative to django-ask-ai |
|---|---|
| `djangoql` | Not natural language; learn a DSL |
| Text-to-SQL (Vanna, WrenAI, …) | Raw SQL, not Django Groups / ORM |
| LangChain SQL agents | Model executes SQL; DIY guardrails |
| BI chat (Metabase AI, …) | Outside your product; no project-structure answers |
| Generic Django chatbots | UI only — no safe data layer |

## Ideas we race (adopted as patterns, not copies)

| Competitor strength | Our equivalent (shipped) |
|---|---|
| Catalog / capabilities API (AskLens) | `GET /ask/capabilities/` + suggestion chips |
| Admin entry point (ai-command / admin-ai-search) | **`AskAdminMixin` per model** (anchored, not one global blob) |
| Chart-ready payloads (ai-lens) | `result.chart` from group-by shapes |
| Dummy/deterministic provider for CI | `mock_llm()` / `DeterministicProvider` |
| Schema tooling | `manage.py ask_ai --doctor` + `ask_eval` |
| Explicit registration (AskLens) | Scopes + visible index — opt-in by Group, not a second catalog DSL |
| Read-only enforcement | AST allowlist + frozen builtins-free namespace + CI hostile corpus |

## The unique combination (say this out loud)

No existing package combines all of:

1. **NL → validated ORM** (not SQL) — LLM proposes; Django executes  
2. **Scopes = Django Groups** — schema, excludes, aggregates-only, row filters in code  
3. **Zero-token library** — host metrics + certified questions + temporal/structure  
4. **Product surfaces** — admin mixin, console/widget, DRF, REPL, schedules, watch  
5. **Project context** — schema, relations, glossary, docs/MCP — not data-only  
6. **Offline-first** — Ollama default; Django is the only hard dependency  
7. **Domain-agnostic engine** — vocabulary lives in host `ask_context.py`

## Positioning statement

> For Django teams who want staff to ask the *project* questions without
> granting a database cursor, `django-ask-ai` is a drop-in app: the LLM
> translates, Django validates and executes under Group scopes, and weekly
> questions become zero-token metrics. Unlike text-to-SQL widgets and
> LangChain admin chats, the model never runs SQL — and every ModelAdmin can
> get an ask panel with one mixin.
