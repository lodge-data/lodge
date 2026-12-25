"""Preload the edges a small rerun's rows already hold, before its row loop."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from itertools import islice
from typing import Any

from sqlalchemy import tuple_
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    MappingValidationError,
    _ResolvedRelationshipMapping,
    _tenant_filter,
)
from backend.modules.ontology.tabular_mapping.materialization.batching import (
    DEFAULT_ROW_WRITE_BATCH_SIZE,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_contributions import (
    ExistingContribution,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _chunked_relationship_keys,
    _identity_values,
    _row_key,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_targets import (
    row_relationship_targets,
)
from backend.modules.ontology.tabular_mapping.materialization.row_prefetch import (
    direct_target_window_scope,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource


def _rows_with_prior_entity(
    rows: RowSource,
    *,
    datatable_id: uuid.UUID,
    validation: MappingValidation,
    existing_contributions: dict[str, ExistingContribution],
    existing_entities_by_id: dict[uuid.UUID, Entity],
) -> Iterator[tuple[int, dict[str, Any], uuid.UUID]]:
    """(row index, row, entity id the row's edges start from) of rows a prior run wrote."""

    for row_index, row in enumerate(rows):
        try:
            identities = _identity_values(
                row,
                validation.identity_columns,
                allow_blank_values=validation.allow_blank_identity_values,
            )
        except MappingValidationError:
            continue
        prior = existing_contributions.get(_row_key(datatable_id, identities))
        if prior is None or prior.entity_id is None:
            continue
        # Inside a branch the contribution still names the Main entity, while
        # the edges live on its branch working copy under a different id.
        # Keying the preload off the contribution would miss every one of them
        # and re-create edges that already exist. On Main the lookup is the
        # identity it has always been.
        source_entity = existing_entities_by_id.get(prior.entity_id)
        yield row_index, row, prior.entity_id if source_entity is None else source_entity.id


def _preload_existing_tabular_relationships(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    datatable_id: uuid.UUID,
    validation: MappingValidation,
    rows: RowSource,
    existing_contributions: dict[str, ExistingContribution],
    existing_entities_by_id: dict[uuid.UUID, Entity],
    resolved_relationship_mappings: list[_ResolvedRelationshipMapping],
) -> dict[tuple[uuid.UUID, uuid.UUID, str], EntityRelationship]:
    relationship_keys: set[tuple[uuid.UUID, uuid.UUID, str]] = set()
    held = _rows_with_prior_entity(
        rows,
        datatable_id=datatable_id,
        validation=validation,
        existing_contributions=existing_contributions,
        existing_entities_by_id=existing_entities_by_id,
    )
    # Large direct targets and identifier targets are looked up one window of
    # source rows at a time. Only rows that already hold an entity can hold an
    # edge, so only they are windowed.
    while window := list(islice(held, DEFAULT_ROW_WRITE_BATCH_SIZE)):
        with direct_target_window_scope(
            [row for _row_index, row, _from_entity_id in window],
            resolved_relationship_mappings=resolved_relationship_mappings,
        ):
            for row_index, row, from_entity_id in window:
                for resolved_rel in resolved_relationship_mappings:
                    rel = resolved_rel.relationship
                    # Join-form targets were never preloaded here (their per-row
                    # fanout lives on the join table, not the source row) - only
                    # the direct FK form resolves from the row's own columns.
                    if rel.get("join_table_id"):
                        continue
                    for _target_identity, target in row_relationship_targets(
                        resolved_rel,
                        row=row,
                        row_index=row_index,
                    ):
                        if target is not None:
                            relationship_keys.add(
                                (from_entity_id, target.id, str(rel["relationship_type"]))
                            )

    if not relationship_keys:
        return {}

    relationships: dict[tuple[uuid.UUID, uuid.UUID, str], EntityRelationship] = {}
    for relationship_key_chunk in _chunked_relationship_keys(relationship_keys, 5000):
        stmt = (
            select(EntityRelationship)
            .where(col(EntityRelationship.project_id) == project_id)
            .where(
                tuple_(
                    col(EntityRelationship.from_entity_id),
                    col(EntityRelationship.to_entity_id),
                    col(EntityRelationship.relationship_type),
                ).in_(relationship_key_chunk)
            )
        )
        stmt = _tenant_filter(stmt, EntityRelationship, tenant_id)
        for relationship in session.scalars(stmt).all():
            relationships[
                (
                    relationship.from_entity_id,
                    relationship.to_entity_id,
                    relationship.relationship_type,
                )
            ] = relationship
    return relationships


__all__ = ["_preload_existing_tabular_relationships"]
