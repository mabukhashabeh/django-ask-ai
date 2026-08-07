# Compatibility & positioning

Honest comparison of `django-ask-ai` with adjacent Django NLQ / AI-admin
packages (research as of August 2026). We are **not** the only NL→ORM tool —
we are a **governed product layer** on top of Django Groups, with zero-token
paths and multi-surface UX.

## At a glance

| Concern | django-ask-ai | django-asklens | django-ai-lens | django-ai-command | django-admin-ai-search |
|---|---|---|---|---|---|
| NL → ORM (not SQL) | Yes | Yes | Yes | Yes | Yes |
| Writes blocked in code | AST allowlist + corpus | QueryPlan | Schema validation | “safe_mode” | Read-only |
| Auth = Django **Groups** scopes | Yes | Catalog perms | Limited | Staff auth | Staff auth |
| Zero-token metrics / certified | Yes | No | No | No | No |
| Schema / today / breakdowns without LLM | Yes | Partial | Partial | No | No |
| Admin per-model mixin | `AskAdminMixin` | Demo UI | API-centric | Global floating chat | Admin search box |
| CLI + DRF API + widget | Yes | DRF-heavy | Library call | CLI + admin chat | Admin only |
| Multi-provider (Ollama default) | Yes | OpenAI-compatible | Gemini | LangChain multi | Host generator |
| Audit log | `AskLog` | Query runs | — | — | — |
| Aggregate cache | Django cache | — | — | — | Optional |

## What we refuse on purpose

- Letting the LLM invent or run **SQL**
- Shipping a general “agent with tools” that can mutate data
- Hardcoding shop/domain vocabulary into the engine

## When to pick a competitor instead

- You want a **catalog DSL / QueryPlan** product → try **django-asklens**
- You are all-in on **Gemini + charts API** only → **django-ai-lens**
- You want a **LangChain admin chatbot** with minimal scope design → **django-ai-command**
- You only need **admin search-box** NL → **django-admin-ai-search**

## When to pick django-ask-ai

- Staff must ask under **different Group visibility**
- Weekly questions should become **zero-token metrics**
- You need **admin + CLI + API + widget** on one pipeline
- You want offline-first (**Ollama**) and CI with `mock_llm()`

See also [`docs/market.md`](docs/market.md) (same content as docs site *Market*).
