"""Relation graph over project models + BFS join pathfinder.

The pathfinder produces the only ``__`` relation paths the validator will
accept for multi-model questions.
"""

from __future__ import annotations

from collections import deque

from .schema import build_tier0_index, compute_schema_hash, get_excluded_fields

# adjacency: model label -> {accessor_name: target_label}
_GRAPH_CACHE: dict[str, dict[str, dict[str, str]]] = {}


def invalidate_graph_cache() -> None:
    _GRAPH_CACHE.clear()


def build_relation_graph() -> dict[str, dict[str, str]]:
    """Adjacency map of visible (non-excluded) relation accessors."""
    key = compute_schema_hash()
    if key in _GRAPH_CACHE:
        return _GRAPH_CACHE[key]

    graph: dict[str, dict[str, str]] = {}
    for info in build_tier0_index():
        edges: dict[str, str] = {}
        for f in info.fields:
            if f.is_relation and f.related_model:
                edges[f.name] = f.related_model
        for r in info.reverse_relations:
            if r.related_model:
                edges[r.name] = r.related_model
        graph[info.label] = edges
    _GRAPH_CACHE.clear()
    _GRAPH_CACHE[key] = graph
    return graph


def find_join_paths(
    source_label: str,
    target_labels: set[str],
    *,
    max_depth: int = 3,
    visible_labels: set[str] | None = None,
) -> dict[str, str]:
    """BFS from source model to each target; returns {target_label: "a__b"}.

    Paths may only traverse models visible to the current scope. Unreachable
    targets are simply absent from the result.
    """
    graph = build_relation_graph()
    if source_label not in graph:
        return {}

    found: dict[str, str] = {}
    remaining = set(target_labels) - {source_label}
    queue: deque[tuple[str, list[str]]] = deque([(source_label, [])])
    seen = {source_label}

    while queue and remaining:
        label, path = queue.popleft()
        if len(path) >= max_depth:
            continue
        for accessor, next_label in sorted(graph.get(label, {}).items()):
            if visible_labels is not None and next_label not in visible_labels:
                continue
            if next_label in seen:
                continue
            seen.add(next_label)
            next_path = path + [accessor]
            if next_label in remaining:
                found[next_label] = "__".join(next_path)
                remaining.discard(next_label)
            queue.append((next_label, next_path))
    return found


def _own_field_names(model: type, visible_labels: set[str] | None) -> set[str]:
    """Visible field names: excludes ask_exclude/PII and relations to
    models outside the scope (an invisible target must not be reachable
    even one hop away)."""
    excluded = get_excluded_fields(model)
    names: set[str] = set()
    for f in model._meta.get_fields():
        name = getattr(f, "name", None)
        if not name or name in excluded:
            continue
        if visible_labels is not None and f.is_relation and f.related_model is not None:
            related_label = f"{f.related_model._meta.app_label}.{f.related_model.__name__}"
            if related_label not in visible_labels:
                continue
        names.add(name)
    return names


def expand_allowed_paths(
    model: type,
    join_paths: dict[str, str],
    *,
    label_to_model: dict[str, type],
    visible_labels: set[str] | None = None,
) -> set[str]:
    """Full lookup-path allowlist for the validator.

    Includes the source model's own visible fields, each join path prefix,
    and each join path extended with the target model's visible fields.
    """
    allowed: set[str] = set(_own_field_names(model, visible_labels))

    for target_label, path in join_paths.items():
        # every prefix of the path is a legal relation lookup
        parts = path.split("__")
        for i in range(1, len(parts) + 1):
            allowed.add("__".join(parts[:i]))
        target = label_to_model.get(target_label)
        if target is None:
            continue
        for name in _own_field_names(target, visible_labels):
            allowed.add(f"{path}__{name}")
    return allowed
