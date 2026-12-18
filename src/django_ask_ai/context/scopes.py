"""Scope resolution and enforcement.

A scope decides, in code (never in the prompt):
- which models are visible (schema filtering happens before the LLM sees them)
- which fields are excluded on top of ask_exclude/PII heuristics
- data mode: full values vs aggregates only
- an optional row filter wrapped around every queryset before execution
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from django.db.models import Q, QuerySet
from django.utils.module_loading import import_string

from ..conf import ask_settings
from ..exceptions import AskConfigError, AskScopeError
from ..introspect.schema import ModelInfo, build_tier0_index


DEFAULT_MIN_GROUP_SIZE = 3


@dataclass
class ResolvedScope:
    name: str
    schema: Any  # "__all__" or list of "app_label" / "app_label.ModelName"
    data_mode: str = "full"
    exclude_paths: set[str] = field(default_factory=set)
    # fields usable only in conditions / only inside safe aggregates
    condition_only_paths: set[str] = field(default_factory=set)
    aggregate_only_paths: set[str] = field(default_factory=set)
    # fewest values an aggregate over an aggregate-only field may combine
    min_group_size: int = DEFAULT_MIN_GROUP_SIZE
    # seconds of a user's released policy aggregates to compare against (0 = off)
    differencing_window: int = 0
    row_filter: Callable[[Any], Any] | None = None
    code_answers: bool = False
    description: str = ""
    # set by resolve_scope_for_user when REQUIRE_VIEW_PERMISSION is on
    permission_user: Any = field(default=None, repr=False, compare=False)
    # set by an agent profile: app labels / model labels the agent may see
    agent_models: tuple[str, ...] | None = None

    # -- visibility ------------------------------------------------------

    def is_model_visible(self, info: ModelInfo) -> bool:
        if not self._may_view(info):
            return False
        if self.agent_models is not None and not _matches_any(info, self.agent_models):
            return False
        if self.schema == "__all__":
            return True
        return _matches_any(info, self.schema)

    def _may_view(self, info: ModelInfo) -> bool:
        """Django's view permission, when REQUIRE_VIEW_PERMISSION applies.

        A model the user may not view is left out of the index entirely, so
        its name, fields and relations never reach the prompt, the
        capabilities payload or an error message.
        """
        user = self.permission_user
        if user is None:
            return True
        return bool(user.has_perm(f"{info.app_label}.view_{info.model_name.lower()}"))

    def visible_index(self) -> list[ModelInfo]:
        """Tier0 index filtered to this scope, with scope excludes applied.

        Relation fields pointing at models outside the scope are removed as
        well: invisible targets must not even be mentionable.
        """
        all_infos = build_tier0_index()
        visible_labels = {i.label for i in all_infos if self.is_model_visible(i)}
        visible = []
        for info in all_infos:
            if info.label not in visible_labels:
                continue
            info = self._apply_field_excludes(info)
            info = self._drop_invisible_relations(info, visible_labels)
            visible.append(info)
        return visible

    @staticmethod
    def _drop_invisible_relations(info: ModelInfo, visible_labels: set[str]) -> ModelInfo:
        def keep(field: Any) -> bool:
            return not (
                getattr(field, "is_relation", False)
                and field.related_model
                and field.related_model not in visible_labels
            )

        fields = [f for f in info.fields if keep(f)]
        reverse = [r for r in info.reverse_relations if keep(r)]
        if len(fields) == len(info.fields) and len(reverse) == len(info.reverse_relations):
            return info
        hidden = {f.name for f in info.fields if not keep(f)}
        return ModelInfo(
            app_label=info.app_label,
            model_name=info.model_name,
            label=info.label,
            verbose_name=info.verbose_name,
            docstring=info.docstring,
            business_note=info.business_note,
            fields=fields,
            excluded_fields=info.excluded_fields | hidden,
            reverse_relations=reverse,
        )

    def _apply_field_excludes(self, info: ModelInfo) -> ModelInfo:
        """Drop fields matched by scope-level exclude paths.

        Exclude entries may be plain field names ("phone") applying to every
        model, or paths ("customer__phone") whose final segment is dropped
        from any model owning it — a field excluded anywhere is excluded
        everywhere.
        """
        if not self.exclude_paths:
            return info
        final_segments = {p.split("__")[-1] for p in self.exclude_paths}
        fields = [f for f in info.fields if f.name not in final_segments]
        if len(fields) == len(info.fields):
            return info
        clone = ModelInfo(
            app_label=info.app_label,
            model_name=info.model_name,
            label=info.label,
            verbose_name=info.verbose_name,
            docstring=info.docstring,
            business_note=info.business_note,
            fields=fields,
            excluded_fields=info.excluded_fields | final_segments,
            reverse_relations=list(info.reverse_relations),
        )
        return clone

    def excluded_field_names(self) -> set[str]:
        return {p.split("__")[-1] for p in self.exclude_paths}

    # -- per-field usage policies -------------------------------------------
    # Like ``exclude``, entries are field names or paths; the final segment
    # applies on every model. Policy fields stay visible to the model (it
    # needs their names to filter or aggregate) but are never returned.

    def condition_only_field_names(self) -> set[str]:
        return {p.split("__")[-1] for p in self.condition_only_paths}

    def aggregate_only_field_names(self) -> set[str]:
        return {p.split("__")[-1] for p in self.aggregate_only_paths}

    def output_hidden_field_names(self) -> set[str]:
        """Fields stripped from any returned row or record."""
        return (
            self.excluded_field_names()
            | self.condition_only_field_names()
            | self.aggregate_only_field_names()
        )

    def field_policy_note(self) -> str:
        """Prompt note telling the model the policy (the validator enforces it)."""
        lines = []
        cond = sorted(self.condition_only_field_names())
        agg = sorted(self.aggregate_only_field_names())
        if cond:
            lines.append(
                "Condition-only fields (use only inside filter()/exclude()/Q(), "
                "never in values, order_by, annotate or aggregates): " + ", ".join(cond)
            )
        if agg:
            lines.append(
                "Aggregate-only fields (use only as Count/Sum/Avg/StdDev/Variance "
                "inside .aggregate(), never filter, return, order or Min/Max them): "
                + ", ".join(agg)
            )
            if self.min_group_size > 1:
                lines.append(
                    "Aggregates over aggregate-only fields must combine at least "
                    f"{self.min_group_size} values; ask about groups, not individuals."
                )
        if not lines:
            return ""
        return "Field policy:\n" + "\n".join(lines)

    # -- row filtering -----------------------------------------------------

    def apply_row_filter(self, queryset: QuerySet, user: Any) -> QuerySet:
        """Wrap the queryset with the scope's row filter, if any."""
        if self.row_filter is None:
            return queryset
        condition = self.row_filter(user)
        if condition is None:
            return queryset.none()
        if isinstance(condition, Q):
            return queryset.filter(condition)
        if isinstance(condition, dict):
            return queryset.filter(**condition)
        raise AskConfigError(
            f"row_filter for scope {self.name!r} must return a Q object, a dict, or None."
        )


def _load_row_filter(spec: Any, scope_name: str) -> Callable[[Any], Any] | None:
    if spec is None:
        return None
    if callable(spec):
        return spec
    try:
        loaded = import_string(spec)
    except ImportError as exc:
        raise AskConfigError(
            f'ASK_AI["SCOPES"][{scope_name!r}]["row_filter"] dotted path {spec!r} '
            f"could not be imported: {exc}"
        ) from exc
    if not callable(loaded):
        raise AskConfigError(f"row_filter {spec!r} for scope {scope_name!r} is not callable.")
    return loaded


def build_scope(name: str) -> ResolvedScope:
    scopes = ask_settings.SCOPES
    if name not in scopes:
        raise AskScopeError(f"Unknown scope {name!r}.", scope=name)
    cfg = scopes[name]
    return ResolvedScope(
        name=name,
        schema=cfg.get("schema", "__all__"),
        data_mode=cfg.get("data", "full"),
        exclude_paths=set(cfg.get("exclude", []) or []),
        condition_only_paths=set(cfg.get("condition_only", []) or []),
        aggregate_only_paths=set(cfg.get("aggregate_only", []) or []),
        min_group_size=int(cfg.get("min_group_size", DEFAULT_MIN_GROUP_SIZE)),
        differencing_window=int(cfg.get("differencing_window", 0)),
        row_filter=_load_row_filter(cfg.get("row_filter"), name),
        code_answers=bool(cfg.get("code_answers", False)),
        description=str(cfg.get("description", "")),
    )


def resolve_scope_for_user(
    user: Any, override: str | None = None, agent_profile: str | None = None
) -> ResolvedScope:
    """Resolve the user's scope (see _resolve_scope) and bind view permissions.

    With ASK_AI["REQUIRE_VIEW_PERMISSION"] on, models the signed-in user has
    no ``view_<model>`` permission for are dropped from the scope's visible
    index, matching the check the executor makes before running a query.

    ``agent_profile`` names an entry of ASK_AI["AGENT_PROFILES"] that narrows
    the result further (see ``context.agent_profiles``); an unknown name
    raises AskScopeError.
    """
    profile = None
    if agent_profile is not None:
        from .agent_profiles import get_agent_profile

        profile = get_agent_profile(agent_profile)
    scope = _resolve_scope(user, override)
    if ask_settings.REQUIRE_VIEW_PERMISSION and getattr(user, "is_authenticated", False):
        scope.permission_user = user
    if profile is not None:
        from .agent_profiles import narrow_scope

        scope = narrow_scope(scope, profile)
    return scope


def _matches_any(info: ModelInfo, entries: Any) -> bool:
    """True when an entry names the model ("app.Model") or its app ("app")."""
    for entry in entries:
        if "." in entry:
            if info.label.lower() == entry.lower():
                return True
        elif info.app_label.lower() == entry.lower():
            return True
    return False


def _resolve_scope(user: Any, override: str | None = None) -> ResolvedScope:
    """Resolve the scope from the user's Django Groups.

    Priority: explicit override (trusted calls without a user, e.g. REPL
    --scope) > the one group name that matches a configured scope (ties
    broken by ASK_AI["SCOPE_PRIORITY"], otherwise refused) > "default" for
    superusers. Regular users with no matching group get AskScopeError —
    access is opt-in, never accidental.

    With a signed-in user an override never replaces the user's own scope:
    it is accepted only when it names that scope, otherwise AskScopeError.
    """
    if override is not None and getattr(user, "is_authenticated", False):
        own = _resolve_scope(user)
        if override != own.name:
            raise AskScopeError(
                "A scope override cannot replace a signed-in user's scope.",
                requested=override,
            )
        return own
    if override is not None:
        return build_scope(override)

    scopes = ask_settings.SCOPES
    if user is not None and getattr(user, "is_authenticated", False):
        group_names = list(user.groups.order_by("name").values_list("name", flat=True))
        matches = [group for group in group_names if group in scopes]
        if matches:
            return build_scope(_pick_scope(matches))
        if getattr(user, "is_superuser", False):
            return build_scope("default")
        raise AskScopeError(
            "None of your groups map to an ask-ai scope.",
            groups=group_names,
        )
    if user is None:
        # trusted in-process calls (shell, code without a user) use default
        return build_scope("default")
    raise AskScopeError("You must be signed in to ask questions.")


def _pick_scope(matches: list[str]) -> str:
    """One scope for a user whose Groups match several configured scopes.

    ASK_AI["SCOPE_PRIORITY"] lists scope names, highest priority first; the
    earliest listed match wins. If none of the matches is listed, the choice
    is ambiguous and refused rather than guessed.
    """
    if len(matches) == 1:
        return matches[0]
    for name in ask_settings.SCOPE_PRIORITY:
        if name in matches:
            return str(name)
    raise AskScopeError(
        f"Your groups match more than one ask-ai scope ({', '.join(matches)}). "
        'Ask an administrator to list the winner in ASK_AI["SCOPE_PRIORITY"].',
        groups=matches,
    )
