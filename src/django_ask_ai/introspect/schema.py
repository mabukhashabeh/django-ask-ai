"""Tier0/Tier1 schema builders from ``model._meta``.

Tier0: one line per model (~15-30 tokens) for the routing index.
Tier1: full field/relation details for the few models a question needs.

Excluded fields (``ask_exclude`` + PII heuristics) are removed here, before
anything reaches the LLM: invisible = nonexistent.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

from django.apps import apps as django_apps

from ..conf import ask_settings

_SCHEMA_HASH_CACHE: dict[str, str] = {}
_TIER0_CACHE: dict[str, list["ModelInfo"]] = {}


def invalidate_schema_cache(**_kwargs: object) -> None:
    """Signal receiver for post_migrate and ``ask_ai --rediscover``."""
    _SCHEMA_HASH_CACHE.clear()
    _TIER0_CACHE.clear()
    from .graph import invalidate_graph_cache

    invalidate_graph_cache()


@dataclass(frozen=True)
class FieldInfo:
    name: str
    internal_type: str
    is_relation: bool = False
    related_model: str | None = None  # "app_label.ModelName"
    choices: tuple[tuple[object, str], ...] = ()
    help_text: str = ""
    verbose_name: str = ""
    null: bool = False


@dataclass
class ModelInfo:
    app_label: str
    model_name: str  # class name
    label: str  # "app_label.ModelName"
    verbose_name: str
    docstring: str
    business_note: str
    fields: list[FieldInfo] = field(default_factory=list)
    excluded_fields: set[str] = field(default_factory=set)
    reverse_relations: list[FieldInfo] = field(default_factory=list)

    @property
    def one_liner(self) -> str:
        desc = self.docstring or self.verbose_name
        return f"{self.label}: {desc}" if desc else self.label

    def visible_field_names(self) -> list[str]:
        return [f.name for f in self.fields]


def _is_pii_name(name: str) -> bool:
    lowered = name.lower()
    return any(p.lower() in lowered for p in ask_settings.PII_FIELD_NAMES)


_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def _name_words(name: str) -> list[str]:
    """``"stripeApiKey"`` / ``"stripe_api_key"`` -> ``["stripe", "api", "key"]``."""
    return [w for w in _CAMEL_BOUNDARY.sub("_", name).lower().split("_") if w]


def is_sensitive_field_name(name: str) -> bool:
    """True when ``name`` contains an entry of ``SENSITIVE_FIELD_NAMES`` as whole words.

    Unlike ``PII_FIELD_NAMES`` (substring match), entries here only match whole
    snake_case or camelCase words, in order: ``"api_key"`` matches
    ``stripe_api_key`` and ``"otp"`` matches ``otp_secret`` but not ``footprint``.
    """
    words = _name_words(name)
    for entry in ask_settings.SENSITIVE_FIELD_NAMES or ():
        needle = _name_words(str(entry))
        n = len(needle)
        if n and any(words[i : i + n] == needle for i in range(len(words) - n + 1)):
            return True
    return False


def get_excluded_fields(model: type) -> set[str]:
    """Union of model ``ask_exclude`` and the PII / sensitive-name heuristics."""
    excluded: set[str] = set(getattr(model, "ask_exclude", []) or [])
    for f in model._meta.get_fields():
        name = getattr(f, "name", "")
        if name and (_is_pii_name(name) or is_sensitive_field_name(name)):
            excluded.add(name)
    return excluded


def build_model_info(model: type) -> ModelInfo:
    meta = model._meta
    excluded = get_excluded_fields(model)
    doc = (model.__doc__ or "").strip().splitlines()
    docstring = doc[0].strip() if doc else ""
    # Django autogenerates "Model(field1, field2)" docstrings; skip those
    if docstring.startswith(f"{model.__name__}("):
        docstring = ""

    info = ModelInfo(
        app_label=meta.app_label,
        model_name=model.__name__,
        label=f"{meta.app_label}.{model.__name__}",
        verbose_name=str(meta.verbose_name),
        docstring=docstring,
        business_note=str(getattr(model, "ask_business", "") or ""),
        excluded_fields=excluded,
    )

    for f in meta.get_fields():
        name = getattr(f, "name", None)
        if not name or name in excluded:
            continue
        if f.is_relation:
            related = f.related_model
            related_label = f"{related._meta.app_label}.{related.__name__}" if related else None
            fi = FieldInfo(
                name=name,
                internal_type=type(f).__name__,
                is_relation=True,
                related_model=related_label,
                help_text=str(getattr(f, "help_text", "") or ""),
                verbose_name=str(getattr(f, "verbose_name", "") or ""),
                null=bool(getattr(f, "null", False)),
            )
            if f.auto_created and not f.concrete:
                info.reverse_relations.append(fi)
            else:
                info.fields.append(fi)
        else:
            choices = _normalize_choices(getattr(f, "choices", None))
            info.fields.append(
                FieldInfo(
                    name=name,
                    internal_type=f.get_internal_type(),
                    choices=choices,
                    help_text=str(getattr(f, "help_text", "") or ""),
                    verbose_name=str(getattr(f, "verbose_name", "") or ""),
                    null=bool(getattr(f, "null", False)),
                )
            )
    return info


def _normalize_choices(raw: Any) -> tuple[tuple[object, str], ...]:
    """Coerce Django choices (tuples, lists, dict entries) into (value, label)."""
    if not raw:
        return ()
    out: list[tuple[object, str]] = []
    for item in list(raw)[:20]:
        if isinstance(item, dict):
            value = item.get("value", item.get("id", item.get("key")))
            label = item.get("label", item.get("name", item.get("display", value)))
            if value is None:
                continue
            out.append((value, str(label)))
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            out.append((item[0], str(item[1])))
        elif isinstance(item, (list, tuple)) and len(item) == 1:
            out.append((item[0], str(item[0])))
        else:
            out.append((item, str(item)))
    return tuple(out)


def iter_project_models() -> list[type]:
    """All installed concrete models except our own bookkeeping models."""
    result = []
    for model in django_apps.get_models():
        if model._meta.app_label == "django_ask_ai":
            continue
        if model._meta.abstract:
            continue
        result.append(model)
    return result


def compute_schema_hash() -> str:
    """Stable hash of all model metadata; changes on migrate."""
    if "hash" in _SCHEMA_HASH_CACHE:
        return _SCHEMA_HASH_CACHE["hash"]
    hasher = hashlib.sha256()
    for model in sorted(iter_project_models(), key=lambda m: m._meta.label):
        hasher.update(model._meta.label.encode())
        for f in model._meta.get_fields():
            hasher.update(f"{getattr(f, 'name', '')}:{type(f).__name__}".encode())
    digest = hasher.hexdigest()
    _SCHEMA_HASH_CACHE["hash"] = digest
    return digest


def build_tier0_index() -> list[ModelInfo]:
    """Cached Tier0 index of every project model."""
    key = compute_schema_hash()
    if key not in _TIER0_CACHE:
        _TIER0_CACHE.clear()
        _TIER0_CACHE[key] = [build_model_info(m) for m in iter_project_models()]
    return _TIER0_CACHE[key]


def render_tier1(info: ModelInfo) -> str:
    """Render one model's Tier1 detail block for the prompt."""
    lines = [f"model {info.label} ({info.verbose_name})"]
    if info.docstring:
        lines.append(f"  about: {info.docstring}")
    if info.business_note:
        lines.append(f"  business: {info.business_note}")
    for f in info.fields:
        parts = [f"  {f.name}: {f.internal_type}"]
        if f.is_relation and f.related_model:
            parts.append(f"-> {f.related_model}")
        if f.choices:
            # labels ride along so non-English questions can match a choice;
            # cap generously — a missing choice makes the model refuse or lie
            rendered = []
            for value, label in f.choices[:24]:
                if label and str(label) != str(value):
                    rendered.append(f"{value}={label}")
                else:
                    rendered.append(str(value))
            if len(f.choices) > 24:
                rendered.append(f"... {len(f.choices) - 24} more")
            parts.append("choices[" + ", ".join(rendered) + "]")
        if f.help_text:
            parts.append(f"# {f.help_text}")
        lines.append(" ".join(parts))
    for r in info.reverse_relations:
        lines.append(f"  {r.name} (reverse) -> {r.related_model}")
    return "\n".join(lines)
