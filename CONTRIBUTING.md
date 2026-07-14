# Contributing

Thanks for helping make Django projects answerable!

## Setup

```console
git clone https://github.com/mabukhashabeh/django-ask-ai
cd django-ask-ai
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pre-commit install
```

## Running tests

```console
pytest                      # full suite (no network needed)
pytest -m security         # validator corpus + scope escapes only
pytest --cov=django_ask_ai # coverage (gate: 92%)
```

The test suite never calls a real LLM. Use `mock_llm` / the
`deterministic` provider in new tests.

## Ground rules

- **Security first.** Any change to `engine/validator.py`,
  `context/scopes.py`, `engine/executor.py`, or `engine/guardrails.py`
  needs tests proving hostile inputs stay blocked. New attack ideas belong
  in `tests/security/corpus.txt` (the corpus only grows).
- **No new hard dependencies.** Django is the only one. Providers use
  stdlib HTTP; SDK-requiring providers go behind extras.
- **Every user-facing error must say what to do next.**
- Adding a provider: subclass `BaseProvider`, register it, add parsing
  tests with mocked HTTP (see `tests/test_provider_parsing.py`), and a row
  in the README provider table.

## Style

`black` + `isort` + `flake8` + `mypy --strict` run via pre-commit. Keep
comments for non-obvious intent only.
