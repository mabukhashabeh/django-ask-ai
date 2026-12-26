"""Settings schema, defaults, and startup validation for the ``ASK_AI`` dict.

Only ``BACKENDS["default"]`` is required. Everything else has production-safe
defaults. Validation fails loudly at startup with actionable messages,
including nearest-key suggestions for typos.
"""

from __future__ import annotations

import difflib
from typing import Any

from django.conf import settings as django_settings

from .exceptions import AskConfigError

DEFAULTS: dict[str, Any] = {
    # providers
    "BACKENDS": {},
    "ROUTING": {},  # task -> backend alias; tasks: translate, format, widget, analysis
    "FALLBACK_CHAIN": [],
    "PROVIDER_TIMEOUT_S": 20,
    "PROVIDER_RETRIES": 2,
    # guardrails
    "DATABASE_ALIAS": "default",
    "MAX_QUERY_COST": 50_000,
    "STATEMENT_TIMEOUT_MS": 4_000,
    "MAX_ROWS": 100,
    "CACHE_AGGREGATES_S": 300,
    # Django cache alias for aggregate answers, route picks, and API sessions.
    "CACHE_ALIAS": "default",
    "SESSION_TTL_S": 86_400,
    # Soft confirm when EXPLAIN cost is above this and below MAX_QUERY_COST.
    # Re-ask with confirm=True to proceed. Set >= MAX_QUERY_COST to disable.
    "CONFIRM_ABOVE_COST": 10_000,
    # context & tokens
    "CONTEXT_TOKEN_BUDGET": 6_000,
    "TIER1_MAX_MODELS": 6,
    "CONTEXT_DOCS": [],
    # Pluggable business KB (LocalDocs, MCP/Jira, …). Consulted only for
    # knowledge/decision intents — never injected into pure data/ORM asks.
    "CONTEXT_PROVIDERS": [],
    "KNOWLEDGE_MAX_SNIPPETS": 5,
    "REDACT_SETTINGS_PATTERNS": ["KEY", "TOKEN", "SECRET", "PASSWORD", "DSN", "CREDENTIAL"],
    # "auto": let the AI select relevant models on large projects, and use the
    # cheap deterministic scorer on small ones / offline. "ai" forces AI
    # routing whenever a real provider is configured; "lexical" forces the
    # deterministic scorer (offline-safe, zero tokens).
    "ROUTER": "auto",
    # projects with more visible models than this narrow via the AI router;
    # smaller schemas are handed to the model directly (no routing needed).
    "ROUTE_AI_MIN_MODELS": 20,
    # scopes
    "SCOPES": {
        "default": {"schema": "__all__", "data": "full", "code_answers": True},
    },
    # On by default: require Django's "<app>.view_<model>" permission for every
    # model a generated query touches (roots, nested querysets, relation hops)
    # and hide models the user cannot view from the schema. Set False to opt out.
    "REQUIRE_VIEW_PERMISSION": True,
    # Scope names, highest priority first: picks the scope for a user whose
    # Groups match several scopes. Without it such a user is refused.
    "SCOPE_PRIORITY": [],
    # Per-object visibility from the project's own rules (off when empty):
    # {"models": ["app.Model", ...], "filter": "dotted.path.to.callable"}.
    # The callable takes (user, queryset) and returns the rows that user may
    # see, e.g. "django_ask_ai.object_permissions.guardian_filter".
    "OBJECT_PERMISSIONS": {},
    # Narrower identities for agents acting for a user (off when empty):
    # {"name": {"models": ["app" | "app.Model", ...], "exclude": ["field", ...]}}.
    # A profile only removes access: the user's scope and permissions still apply.
    "AGENT_PROFILES": {},
    # audit & privacy
    "AUDIT": True,
    "AUDIT_STORE_PROMPTS": False,
    # Fail closed on auditing: refuse before any query when AskLog is
    # unreachable, and withhold the answer when its AskLog row cannot be
    # written. Off by default (a failed audit write is then only skipped).
    "AUDIT_REQUIRED": False,
    "PII_FIELD_NAMES": ["email", "phone", "ssn", "iban", "card", "password", "token"],
    # Secrets and identity documents, matched as whole snake_case words (so
    # "otp" hides "otp_secret" but not "footprint"). Multi-word entries match
    # consecutive words: "api_key" hides "stripe_api_key". [] turns it off.
    "SENSITIVE_FIELD_NAMES": [
        "secret",
        "api_key",
        "apikey",
        "private_key",
        "session_key",
        "session_data",
        "salt",
        "otp",
        "totp",
        "mfa",
        "jwt",
        "cvv",
        "cvc",
        "pin",
        "passport",
        "national_id",
        "tax_id",
        "date_of_birth",
        "dob",
    ],
    # surfaces
    "API_THROTTLE_RATE": "30/min",
    "SCHEDULES": [],
    "PROMPT_VERSION": "1",
    # anomaly sentinel (watched CertifiedQuestion snapshots)
    "ANOMALY_ZSCORE": 3.0,
    "ANOMALY_MIN_SAMPLES": 7,
    "ANOMALY_PERCENT_CHANGE": 2.0,  # 2.0 = 200% move vs baseline mean
}

VALID_TASKS = {"translate", "format", "widget", "analysis", "route"}
VALID_DATA_MODES = {"full", "aggregates_only"}
VALID_ROUTERS = {"auto", "ai", "lexical", "embeddings"}

_BACKEND_KEYS = {"PROVIDER", "MODEL", "API_KEY", "BASE_URL", "OPTIONS"}
_SCOPE_KEYS = {
    "schema",
    "data",
    "exclude",
    "row_filter",
    "code_answers",
    "description",
    "condition_only",
    "aggregate_only",
    "min_group_size",
    "differencing_window",
}


def _suggest(key: str, valid: set[str] | list[str]) -> str:
    matches = difflib.get_close_matches(key, list(valid), n=1, cutoff=0.6)
    return f" Did you mean {matches[0]!r}?" if matches else ""


class AskAISettings:
    """Lazy accessor over ``settings.ASK_AI`` merged with defaults."""

    def __init__(self) -> None:
        self._cache: dict[str, Any] | None = None

    @property
    def _user(self) -> dict[str, Any]:
        return getattr(django_settings, "ASK_AI", {}) or {}

    def _merged(self) -> dict[str, Any]:
        if self._cache is None:
            merged = dict(DEFAULTS)
            merged.update(self._user)
            # user scopes extend defaults rather than dropping "default"
            scopes = dict(DEFAULTS["SCOPES"])
            scopes.update(self._user.get("SCOPES", {}))
            merged["SCOPES"] = scopes
            self._cache = merged
        return self._cache

    def reload(self) -> None:
        """Drop the merged cache (used by tests via override_settings)."""
        self._cache = None

    def __getattr__(self, name: str) -> Any:
        merged = self._merged()
        if name in merged:
            return merged[name]
        raise AttributeError(name)

    # -- validation ------------------------------------------------------

    def validate(self) -> None:
        """Validate the full ASK_AI dict; raise AskConfigError with guidance."""
        user = self._user
        if not isinstance(user, dict):
            raise AskConfigError("ASK_AI must be a dict.")

        for key in user:
            if key not in DEFAULTS:
                raise AskConfigError(f"Unknown ASK_AI key {key!r}.{_suggest(key, set(DEFAULTS))}")

        self._validate_backends()
        self._validate_routing()
        self._validate_scopes()
        self._validate_numbers()
        self._validate_router()
        if not isinstance(self._merged()["REQUIRE_VIEW_PERMISSION"], bool):
            raise AskConfigError('ASK_AI["REQUIRE_VIEW_PERMISSION"] must be True or False.')
        self._validate_object_permissions()
        self._validate_agent_profiles()
        self._validate_audit_required()
        self._validate_differencing()

    def _validate_audit_required(self) -> None:
        merged = self._merged()
        if not isinstance(merged["AUDIT_REQUIRED"], bool):
            raise AskConfigError('ASK_AI["AUDIT_REQUIRED"] must be True or False.')
        if merged["AUDIT_REQUIRED"] and not merged["AUDIT"]:
            raise AskConfigError(
                'ASK_AI["AUDIT_REQUIRED"] needs ASK_AI["AUDIT"] = True: '
                "answers cannot require an audit row that is never written."
            )

    def _validate_differencing(self) -> None:
        merged = self._merged()
        for name, scope in merged["SCOPES"].items():
            window = scope.get("differencing_window", 0)
            if isinstance(window, bool) or not isinstance(window, int) or window < 0:
                raise AskConfigError(
                    f'ASK_AI["SCOPES"][{name!r}]["differencing_window"] must be a number '
                    "of seconds >= 0 (0 turns the guard off)."
                )
            if window and not merged["AUDIT_REQUIRED"]:
                raise AskConfigError(
                    f'ASK_AI["SCOPES"][{name!r}]["differencing_window"] needs '
                    'ASK_AI["AUDIT_REQUIRED"] = True: the guard compares against '
                    "earlier answers in AskLog, so an answer must not be released "
                    "without its audit row."
                )

    def _validate_backends(self) -> None:
        backends = self._merged()["BACKENDS"]
        if not isinstance(backends, dict) or "default" not in backends:
            raise AskConfigError(
                'ASK_AI["BACKENDS"] must be a dict containing a "default" backend, e.g. '
                '{"default": {"PROVIDER": "ollama", "MODEL": "llama3", '
                '"BASE_URL": "http://localhost:11434"}}.'
            )
        for alias, cfg in backends.items():
            if not isinstance(cfg, dict):
                raise AskConfigError(f'ASK_AI["BACKENDS"][{alias!r}] must be a dict.')
            for key in cfg:
                if key not in _BACKEND_KEYS:
                    raise AskConfigError(
                        f'Unknown key {key!r} in ASK_AI["BACKENDS"][{alias!r}].'
                        f"{_suggest(key, _BACKEND_KEYS)}"
                    )
            if "PROVIDER" not in cfg:
                raise AskConfigError(f'ASK_AI["BACKENDS"][{alias!r}] is missing "PROVIDER".')
            if "MODEL" not in cfg:
                raise AskConfigError(f'ASK_AI["BACKENDS"][{alias!r}] is missing "MODEL".')
        for alias in self._merged()["FALLBACK_CHAIN"]:
            if alias not in backends:
                raise AskConfigError(
                    f'ASK_AI["FALLBACK_CHAIN"] references unknown backend {alias!r}.'
                    f"{_suggest(alias, set(backends))}"
                )

    def _validate_routing(self) -> None:
        routing = self._merged()["ROUTING"]
        backends = self._merged()["BACKENDS"]
        for task, alias in routing.items():
            if task not in VALID_TASKS:
                raise AskConfigError(
                    f'Unknown task {task!r} in ASK_AI["ROUTING"].{_suggest(task, VALID_TASKS)}'
                )
            if alias not in backends:
                raise AskConfigError(
                    f'ASK_AI["ROUTING"][{task!r}] references unknown backend {alias!r}.'
                    f"{_suggest(alias, set(backends))}"
                )

    def _validate_scopes(self) -> None:
        scopes = self._merged()["SCOPES"]
        for name, scope in scopes.items():
            if not isinstance(scope, dict):
                raise AskConfigError(f'ASK_AI["SCOPES"][{name!r}] must be a dict.')
            for key in scope:
                if key not in _SCOPE_KEYS:
                    raise AskConfigError(
                        f'Unknown key {key!r} in ASK_AI["SCOPES"][{name!r}].'
                        f"{_suggest(key, _SCOPE_KEYS)}"
                    )
            schema = scope.get("schema", "__all__")
            if schema != "__all__" and not isinstance(schema, (list, tuple)):
                raise AskConfigError(
                    f'ASK_AI["SCOPES"][{name!r}]["schema"] must be "__all__" or a list '
                    'of "app_label" / "app_label.ModelName" strings.'
                )
            data = scope.get("data", "full")
            if data not in VALID_DATA_MODES:
                raise AskConfigError(
                    f'ASK_AI["SCOPES"][{name!r}]["data"] must be one of '
                    f"{sorted(VALID_DATA_MODES)}, got {data!r}."
                )
            row_filter = scope.get("row_filter")
            if row_filter is not None and not (isinstance(row_filter, str) or callable(row_filter)):
                raise AskConfigError(
                    f'ASK_AI["SCOPES"][{name!r}]["row_filter"] must be a dotted-path '
                    "string or a callable(user) -> Q/dict."
                )
            self._validate_field_policies(name, scope)
        priority = self._merged()["SCOPE_PRIORITY"]
        if not isinstance(priority, (list, tuple)) or not all(isinstance(n, str) for n in priority):
            raise AskConfigError('ASK_AI["SCOPE_PRIORITY"] must be a list of scope names.')
        for name in priority:
            if name not in scopes:
                raise AskConfigError(
                    f'ASK_AI["SCOPE_PRIORITY"] references unknown scope {name!r}.'
                    f"{_suggest(name, set(scopes))}"
                )

    @staticmethod
    def _validate_field_policies(name: str, scope: dict[str, Any]) -> None:
        finals: dict[str, set[str]] = {}
        for key in ("condition_only", "aggregate_only"):
            entries = scope.get(key, [])
            if not isinstance(entries, (list, tuple)) or not all(
                isinstance(e, str) and e for e in entries
            ):
                raise AskConfigError(
                    f'ASK_AI["SCOPES"][{name!r}][{key!r}] must be a list of field '
                    'names or paths, e.g. ["salary"] or ["employee__salary"].'
                )
            finals[key] = {e.split("__")[-1] for e in entries}
        size = scope.get("min_group_size", 3)
        if isinstance(size, bool) or not isinstance(size, int) or size < 1:
            raise AskConfigError(
                f'ASK_AI["SCOPES"][{name!r}]["min_group_size"] must be an integer >= 1 '
                "(1 turns the check off)."
            )
        both = finals["condition_only"] & finals["aggregate_only"]
        if both:
            raise AskConfigError(
                f'ASK_AI["SCOPES"][{name!r}]: {sorted(both)} listed in both '
                '"condition_only" and "aggregate_only"; pick one policy per field.'
            )

    def _validate_numbers(self) -> None:
        merged = self._merged()
        for key in (
            "PROVIDER_TIMEOUT_S",
            "PROVIDER_RETRIES",
            "MAX_QUERY_COST",
            "STATEMENT_TIMEOUT_MS",
            "MAX_ROWS",
            "CACHE_AGGREGATES_S",
            "SESSION_TTL_S",
            "CONFIRM_ABOVE_COST",
            "CONTEXT_TOKEN_BUDGET",
            "TIER1_MAX_MODELS",
            "ROUTE_AI_MIN_MODELS",
            "KNOWLEDGE_MAX_SNIPPETS",
        ):
            value = merged[key]
            if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
                raise AskConfigError(f"ASK_AI[{key!r}] must be a non-negative number.")
        providers = merged.get("CONTEXT_PROVIDERS")
        if providers is not None and not isinstance(providers, (list, tuple)):
            raise AskConfigError('ASK_AI["CONTEXT_PROVIDERS"] must be a list.')

    def _validate_object_permissions(self) -> None:
        value = self._merged()["OBJECT_PERMISSIONS"]
        key = 'ASK_AI["OBJECT_PERMISSIONS"]'
        if not isinstance(value, dict):
            raise AskConfigError(
                f"{key} must be a dict like "
                '{"models": ["app.Model"], "filter": "path.to.callable"}.'
            )
        if not value:
            return
        unknown = sorted(set(value) - {"models", "filter"})
        if unknown:
            raise AskConfigError(f'{key} has unknown keys {unknown}; use "models" and "filter".')
        if not isinstance(value.get("filter"), str) or not value["filter"]:
            raise AskConfigError(f'{key}["filter"] must be a dotted path to a callable.')
        models = value.get("models")
        if not isinstance(models, (list, tuple)) or not all(isinstance(m, str) for m in models):
            raise AskConfigError(f'{key}["models"] must be a list of "app_label.Model" labels.')
        from django.apps import apps

        for label in models:
            try:
                apps.get_model(label)
            except (LookupError, ValueError):
                raise AskConfigError(f'{key}["models"]: unknown model {label!r}.') from None

    def _validate_agent_profiles(self) -> None:
        from .context.agent_profiles import validate_agent_profiles

        validate_agent_profiles(self._merged()["AGENT_PROFILES"])

    def _validate_router(self) -> None:
        router = self._merged()["ROUTER"]
        if router not in VALID_ROUTERS:
            raise AskConfigError(
                f'ASK_AI["ROUTER"] must be one of {sorted(VALID_ROUTERS)}, got {router!r}.'
                f"{_suggest(str(router), VALID_ROUTERS)}"
            )


ask_settings = AskAISettings()
