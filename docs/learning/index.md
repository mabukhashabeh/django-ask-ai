# Learning track: how this LLM integration actually works

This package doubles as a study guide for developers who have never built
with LLMs. Each chapter maps a concept to the exact file implementing it,
so you can read theory and real code side by side.

| Chapter | Concept | Code to read along |
|---|---|---|
| [1. Talking to an LLM](01-talking-to-llms.md) | APIs, tokens, system vs user prompts, JSON mode | `providers/base.py`, `providers/ollama.py` |
| [2. Prompt engineering](02-prompt-engineering.md) | Typed outputs, few-shot vs schema, repair loops | `engine/prompts.py`, `engine/outputs.py` |
| [3. Context engineering](03-context-engineering.md) | Why context beats fine-tuning; budgets; routing | `context/builder.py`, `introspect/router.py` |
| [4. Guarding LLM output](04-guarding-output.md) | Treating output as hostile input; AST validation | `engine/validator.py`, `tests/security/corpus.txt` |
| [5. Productionizing](05-productionizing.md) | Fallbacks, circuit breakers, caching, audit, evals | `providers/router.py`, `engine/pipeline.py` |

Suggested path: read a chapter, then run the example project and watch the
concepts fire — `python manage.py ask_ai "..." --show-qs` shows you the
translation step, and `AskLog` in admin shows tokens and stage timings.
