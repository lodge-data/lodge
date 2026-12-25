"""Bounded cache state for one streamed relationship match window."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from backend.modules.ontology.projection_registry.deterministic_relationships import (
    TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY,
    stable_relationship_contribution_key,
)
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization import (
    relationship_contribution_cache,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_relationships import (
    ExistingRelationshipCache,
    RelationshipKey,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_buffers import (
    TabularRelationshipRef,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows


def relationship_contribution_key(
    *,
    relationship: dict[str, Any],
    mapping_id: uuid.UUID,
    row_key: str,
    from_entity_id: uuid.UUID,
    to_entity_id: uuid.UUID,
) -> str:
    return stable_relationship_contribution_key(
        projector_key=TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY,
        source_scope={
            "mapping_id": str(mapping_id),
            "row_key": row_key,
            "source_columns": list(relationship["source_columns"]),
        },
        relationship_type=relationship["relationship_type"],
        from_entity_id=from_entity_id,
        to_entity_id=to_entity_id,
    )


def can_buffer_relationship_values(
    *,
    validation: MappingValidation,
    endpoint_created: bool,
    contribution_key: str,
    contribution_ids: dict[str, uuid.UUID],
) -> bool:
    return (
        validation.property_provenance_mode == "row"
        and endpoint_created
        and contribution_key not in contribution_ids
    )


@contextmanager
def join_match_window(
    *,
    relationship_cache: dict[RelationshipKey, TabularRelationshipRef],
    contribution_cache: dict[str, uuid.UUID],
    result: MaterializedRows,
    relationship: dict,
    mapping_id: uuid.UUID,
    row_key: str,
    source_entity_id: uuid.UUID,
    source_created: bool,
    target_ids: list[uuid.UUID],
) -> Iterator[None]:
    """Prefetch and release only the edge keys in one match subwindow."""

    relationship_type = str(relationship["relationship_type"])
    edge_keys = {(source_entity_id, target_id, relationship_type) for target_id in target_ids}
    contribution_keys = {
        relationship_contribution_key(
            relationship=relationship,
            mapping_id=mapping_id,
            row_key=row_key,
            from_entity_id=source_entity_id,
            to_entity_id=target_id,
        )
        for target_id in target_ids
    }
    if not source_created:
        relationship_cache.prefetch(edge_keys)  # type: ignore[attr-defined]
        result.prefetch_stamped_edges(edge_keys)
    added_contributions: set[str] = set()
    if isinstance(
        contribution_cache, relationship_contribution_cache.RelationshipContributionIdCache
    ):
        if source_created:
            for key in contribution_keys:
                contribution_cache.expect_new(key)
        else:
            added_contributions = contribution_cache.prefetch_additional(contribution_keys)
    try:
        yield
    finally:
        if isinstance(relationship_cache, ExistingRelationshipCache):
            relationship_cache.release_keys(edge_keys)
        if isinstance(
            contribution_cache,
            relationship_contribution_cache.RelationshipContributionIdCache,
        ):
            contribution_cache.release_keys(added_contributions | contribution_keys)


__all__ = [
    "can_buffer_relationship_values",
    "join_match_window",
    "relationship_contribution_key",
]
