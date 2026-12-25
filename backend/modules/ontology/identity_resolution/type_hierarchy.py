"""DAG-depth and hierarchy helpers for project entity type graphs."""

from __future__ import annotations

from collections.abc import Mapping

_MAX_DAG_DEPTH = 64
# ``world_object`` is the universal root of the rigid world-type DAG, not a
# comparability family. The family anchor is its immediate child (actor,
# place, offering, authority_record, and so on). Projects without this
# universal root retain the existing topmost-root behavior.
_UNIVERSAL_WORLD_ROOTS = frozenset({"world_object"})


def normalize_type_name(entity_type: str | None) -> str:
    return str(entity_type or "").strip().lower()


def dag_root(entity_type: str, parent_by_type: Mapping[str, str | None]) -> str:
    """Walk ``parent_type`` to the rigid-family anchor."""

    seen: set[str] = set()
    current = entity_type
    for _ in range(_MAX_DAG_DEPTH):
        if current in seen:
            break
        seen.add(current)
        parent = parent_by_type.get(current)
        if not parent or parent == current:
            return current
        if parent in _UNIVERSAL_WORLD_ROOTS:
            return current
        current = parent
    return current


def depths_from_parent_map(
    parent_by_type: Mapping[str, str | None],
    entity_types: set[str],
) -> dict[str, int]:
    depths: dict[str, int] = {}
    for raw_type in entity_types:
        current = normalize_type_name(raw_type)
        depth = 0
        seen: set[str] = set()
        while current not in seen and depth < _MAX_DAG_DEPTH:
            seen.add(current)
            parent = parent_by_type.get(current)
            if not parent or parent == current:
                break
            depth += 1
            current = parent
        depths[raw_type] = depth
    return depths


def same_or_descendant_type(
    source_type: str,
    target_type: str,
    *,
    parent_by_type: Mapping[str, str | None],
) -> bool:
    """Whether source equals or descends from target in a loaded type DAG."""

    source = normalize_type_name(source_type)
    target = normalize_type_name(target_type)
    if source == target:
        return True
    if source not in parent_by_type or target not in parent_by_type:
        return False
    seen: set[str] = set()
    current = source
    for _ in range(_MAX_DAG_DEPTH):
        if current in seen:
            return False
        seen.add(current)
        parent = parent_by_type.get(current)
        if parent == target:
            return True
        if parent is None:
            return False
        current = parent
    return False
