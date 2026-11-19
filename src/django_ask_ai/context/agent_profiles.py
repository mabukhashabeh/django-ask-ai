"""Agent profiles: run an agent with less access than the user it acts for.

An MCP client or agent that signs in as a person can otherwise read
everything that person can. ``ASK_AI["AGENT_PROFILES"]`` names narrower
identities::

    "AGENT_PROFILES": {
        "orders-bot": {"models": ["shop.Order"], "exclude": ["total"]},
    }

A profile can only remove access. Its ``models`` (app labels or
``app_label.Model``) are intersected with the user's scope and view
permissions, and its ``exclude`` fields are added to the scope's excludes.
Superusers are narrowed the same way. The narrowed scope is named
``"<scope>+agent:<profile>"``, so audit rows show the profile and cached
answers from wider calls are never reused.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from ..exceptions import AskConfigError, AskScopeError

if TYPE_CHECKING:
    from .scopes import ResolvedScope

SETTING = 'ASK_AI["AGENT_PROFILES"]'
NAME_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
KEYS = {"models", "exclude"}


@dataclass(frozen=True)
class AgentProfile:
    name: str
    models: tuple[str, ...]
    exclude: tuple[str, ...] = ()


def validate_agent_profiles(value: Any) -> None:
    """Raise AskConfigError unless ``value`` is a valid AGENT_PROFILES dict."""
    if not isinstance(value, dict):
        raise AskConfigError(
            f'{SETTING} must be a dict like {{"name": {{"models": ["app.Model"]}}}}.'
        )
    from django.apps import apps

    for name, cfg in value.items():
        key = f"{SETTING}[{name!r}]"
        if not isinstance(name, str) or not NAME_PATTERN.match(name):
            raise AskConfigError(
                f"{key}: profile names use letters, digits, '-' and '_' (at most 40)."
            )
        if not isinstance(cfg, dict):
            raise AskConfigError(f'{key} must be a dict like {{"models": ["app.Model"]}}.')
        unknown = sorted(set(cfg) - KEYS)
        if unknown:
            raise AskConfigError(f'{key} has unknown keys {unknown}; use "models" and "exclude".')
        models = cfg.get("models")
        if (
            not isinstance(models, (list, tuple))
            or not models
            or not all(isinstance(m, str) and m for m in models)
        ):
            raise AskConfigError(f'{key}["models"] must be a non-empty list of model labels.')
        for entry in models:
            try:
                if "." in entry:
                    apps.get_model(entry)
                else:
                    apps.get_app_config(entry)
            except (LookupError, ValueError):
                raise AskConfigError(f'{key}["models"]: unknown app or model {entry!r}.') from None
        exclude = cfg.get("exclude", [])
        if not isinstance(exclude, (list, tuple)) or not all(
            isinstance(f, str) and f for f in exclude
        ):
            raise AskConfigError(f'{key}["exclude"] must be a list of field names or paths.')


def get_agent_profile(name: str) -> AgentProfile:
    """Return the configured profile, or raise AskScopeError (fail closed)."""
    from ..conf import ask_settings

    profiles = ask_settings.AGENT_PROFILES or {}
    cfg = profiles.get(name) if isinstance(name, str) else None
    if not isinstance(cfg, dict):
        raise AskScopeError("This agent profile is not configured.")
    return AgentProfile(
        name=name,
        models=tuple(cfg.get("models") or ()),
        exclude=tuple(cfg.get("exclude") or ()),
    )


def require_agent_profile(name: str | None) -> None:
    """AskConfigError for an unknown profile name (for server start-up)."""
    if name is None:
        return
    try:
        get_agent_profile(name)
    except AskScopeError:
        raise AskConfigError(f"Unknown agent profile {name!r}; add it to {SETTING}.") from None


def narrow_scope(scope: ResolvedScope, profile: AgentProfile) -> ResolvedScope:
    """A copy of ``scope`` that can see at most what ``profile`` allows."""
    allowed = profile.models
    if scope.agent_models is not None:
        # never widen an already narrowed scope: keep entries both allow
        allowed = tuple(m for m in allowed if m in scope.agent_models)
    return replace(
        scope,
        name=f"{scope.name}+agent:{profile.name}",
        exclude_paths=set(scope.exclude_paths) | set(profile.exclude),
        agent_models=allowed,
    )
