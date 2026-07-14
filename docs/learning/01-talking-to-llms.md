# Chapter 1 — Talking to an LLM

## The API shape

Every LLM provider — OpenAI, Anthropic, a local Ollama — exposes roughly
the same thing: *send messages, get text back*.

```json
POST /api/chat
{
  "model": "llama3.1",
  "messages": [
    {"role": "system", "content": "You translate questions into Django ORM."},
    {"role": "user", "content": "how many orders were paid?"}
  ]
}
```

- The **system** message sets behavior and rules. Users never see it.
- The **user** message is the actual input.
- The response is one assistant message: plain text.

That's the whole trick. Everything else — agents, RAG, tools — is
scaffolding around this call. Look at `OllamaProvider.complete()` in
`src/django_ask_ai/providers/ollama.py`: it's ~30 lines, standard-library
HTTP, no SDK. All ten providers in this package are variations on that
theme, which is why `BaseProvider` (in `providers/base.py`) can define one
tiny interface:

```python
def complete(self, *, system, user, json_schema=None, timeout_s=20.0,
             max_tokens=1024) -> ProviderResponse: ...
```

## Tokens: the currency

Models don't see characters; they see **tokens** (≈ 4 characters or ¾ of a
word in English). You pay per token, wait per token, and every model has a
context window limit (8k–200k+ tokens). Three consequences drive this
package's design:

1. **Never send what you don't need** → context is tiered and budgeted
   (chapter 3).
2. **Count what you send** → `ProviderResponse.tokens_in/out` flow into the
   audit log so you can see cost per question.
3. **Cap what comes back** → `max_tokens` on every call.

## Determinism (or lack of it)

The same prompt can yield different answers. For a *product* that's a bug,
not a feature. Mitigations used here:

- Ask for **structured output** (JSON, chapter 2) — much more stable than
  prose.
- Do all deterministic work (routing, validation, permissions) **outside**
  the LLM in plain Python.
- For tests, replace the LLM entirely: `mock_llm()` and
  `DeterministicProvider` in `src/django_ask_ai/testing.py`.

## JSON mode

Most providers accept a flag forcing syntactically valid JSON output
(`"format": "json"` on Ollama, `response_format` on OpenAI). Valid JSON ≠
correct schema, so we still parse and check (chapter 2), but it eliminates
a whole class of "Sure! Here's your JSON:" failures. Providers declare
`supports_json_mode`; those without it (Anthropic) get fenced-JSON
extraction instead.

## Try it

```console
cd example_project
python manage.py ask_ai "how many orders were paid?" --show-qs
```

Then read `AskLog` in the admin: tokens in/out is the raw economics of the
call you just made.
