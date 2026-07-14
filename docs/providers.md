# Providers

Every provider speaks plain HTTPS from the standard library — no SDK
lock-in, no transitive dependency surprises. Bedrock is the one exception
(SigV4 needs boto3, behind the `[bedrock]` extra).

## Configuration

```python
ASK_AI = {
    "BACKENDS": {
        "default": {"PROVIDER": "ollama", "MODEL": "llama3.1",
                    "BASE_URL": "http://localhost:11434"},
        "smart":   {"PROVIDER": "anthropic", "MODEL": "claude-sonnet-4-5",
                    "API_KEY": os.environ["ANTHROPIC_API_KEY"]},
        "fast":    {"PROVIDER": "groq", "MODEL": "llama-3.3-70b-versatile",
                    "API_KEY": os.environ["GROQ_API_KEY"]},
    },
    # route logical tasks to backends
    "ROUTING": {
        "translate": "default",   # question -> ORM (structured, cheap)
        "format": "fast",         # result -> prose (fast, friendly)
        "analysis": "smart",      # ask_explain / ask_fix (needs depth)
    },
    # if the routed backend fails, try these in order
    "FALLBACK_CHAIN": ["fast", "smart"],
    "PROVIDER_TIMEOUT_S": 20,
    "PROVIDER_RETRIES": 2,
}
```

Retries use exponential backoff with jitter. Three consecutive failures
open a circuit breaker that skips the backend for 60 seconds while
fallbacks carry the load.

## Supported providers

| `PROVIDER` | Notes |
|---|---|
| `ollama` | local/offline default; JSON mode; `BASE_URL` defaults to `http://localhost:11434` |
| `openai` | chat completions; JSON mode |
| `anthropic` | messages API; fenced-JSON extraction |
| `gemini` | generateContent; JSON mode |
| `groq` | OpenAI-compatible |
| `mistral` | OpenAI-compatible |
| `together` | OpenAI-compatible |
| `cohere` | v2 chat; JSON mode |
| `azure_openai` | `BASE_URL` = full deployment endpoint; `OPTIONS={"api_version": ...}` |
| `bedrock` | `pip install "django-ask-ai[bedrock]"`; `OPTIONS={"region": ...}` |

Any OpenAI-compatible server (vLLM, LM Studio, LiteLLM, llama.cpp) works
via `"PROVIDER": "openai"` plus a custom `BASE_URL`.

## Writing your own

```python
from django_ask_ai.providers.base import BaseProvider, ProviderResponse, register_provider

class MyProvider(BaseProvider):
    name = "mine"
    supports_json_mode = True

    def complete(self, *, system, user, json_schema=None, timeout_s=20.0, max_tokens=1024):
        data = self._post_json(f"{self.base_url}/chat", {...}, timeout_s=timeout_s)
        return ProviderResponse(text=..., tokens_in=..., tokens_out=...)

register_provider("mine", MyProvider)
```

Or ship it as a separate package with an entry point:

```toml
[project.entry-points."django_ask_ai.providers"]
mine = "my_pkg.provider:MyProvider"
```

API keys are never logged; provider `repr` redacts them.
