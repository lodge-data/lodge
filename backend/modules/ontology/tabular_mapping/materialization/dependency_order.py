"""Dependency ordering for tabular ontology materialization refresh."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from backend.modules.ontology.tabular_mapping.lineage import mapping_dependency_ids


def dependency_ordered_mapping_ids(
    snapshots: list[dict[str, Any]],
    current_reference_ids: Mapping[uuid.UUID, uuid.UUID] | None = None,
) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
    """Order mappings so each refreshes after the mappings it targets.

    ``current_reference_ids`` translates a stored target id (any version of a
    mapping) to the active mapping it resolves to, so a reference to an
    earlier version still orders its dependent after the current one.
    """
    translate = current_reference_ids or {}
    by_id = {snapshot["mapping_id"]: snapshot for snapshot in snapshots}
    source_order = list(by_id)
    permanent: set[uuid.UUID] = set()
    temporary: set[uuid.UUID] = set()
    ordered: list[uuid.UUID] = []
    cycle_ids: set[uuid.UUID] = set()

    def visit(mapping_id: uuid.UUID) -> None:
        if mapping_id in permanent:
            return
        if mapping_id in temporary:
            cycle_ids.add(mapping_id)
            return
        temporary.add(mapping_id)
        for stored_id in mapping_dependency_ids(by_id[mapping_id]["mapping_config"]):
            dependency_id = translate.get(stored_id, stored_id)
            if dependency_id in by_id:
                visit(dependency_id)
        temporary.remove(mapping_id)
        permanent.add(mapping_id)
        ordered.append(mapping_id)

    for mapping_id in source_order:
        visit(mapping_id)
    if cycle_ids:
        return source_order, sorted(cycle_ids, key=str)
    return ordered, []


__all__ = ["dependency_ordered_mapping_ids"]
