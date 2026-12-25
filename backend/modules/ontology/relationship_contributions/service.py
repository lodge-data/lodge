"""Shared relationship contribution helpers."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from itertools import batched
from typing import Any, Iterable, Protocol

from sqlalchemy import text, update
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    exact_branch_scope_clause,
)
from backend.core.ontology.branch_visibility import same_scope_sql
from backend.models.base import utcnow
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.modules.asset_locators import validate_asset_locator
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import (
    ProjectionContractError,
    ProjectionEnvelope,
    generated_entity_projection_column_values,
    require_projection_envelope,
)
from backend.modules.ontology.relationship_contributions.bulk_writes import (
    persist_contribution_rows,
    update_contribution_rows,
)
from backend.modules.ontology.relationship_contributions.cleanup import (
    RELATIONSHIP_CONTRIBUTION_STATUS_ACTIVE,
    RELATIONSHIP_CONTRIBUTION_STATUS_STALE,
    create_relationship_contribution_active_key_table,
    delete_stale_relationship_contributions,
    delete_stale_relationship_contributions_using_active_key_table,
    drop_relationship_contribution_active_key_table,
    stage_relationship_contribution_active_keys,
)

_RELATIONSHIP_CONTRIBUTION_LOOKUP_CHUNK_SIZE = 5000


class RelationshipContributionEdgeRef(Protocol):
    id: uuid.UUID
    project_id: uuid.UUID
    relationship_type: str


def upsert_relationship_contribution(
    session: Session,
    *,
    project_id: uuid.UUID,
    relationship: EntityRelationship | None,
    contribution_key: str,
    relationship_type: str,
    from_entity_id: uuid.UUID,
    to_entity_id: uuid.UUID,
    relationship_properties: Mapping[str, Any] | None = None,
    source_locator: Mapping[str, Any] | None = None,
    source_locator_validated: bool = False,
    evidence_locator: Mapping[str, Any] | None = None,
    evidence_locator_validated: bool = False,
    evidence_summary: str | None = None,
    projection_envelope: ProjectionEnvelope | None = None,
    polarity: str = "asserted",
    skip_existing_lookup: bool = False,
    existing_contribution_ids_by_key: dict[str, uuid.UUID] | None = None,
    pending_existing_updates: list[dict[str, Any]] | None = None,
    pending_existing_update_index: dict[uuid.UUID, int] | None = None,
    pending_new_contributions: list[OntologyRelationshipContribution] | None = None,
    flush: bool = True,
) -> OntologyRelationshipContribution:
    """Create or update one source-backed relationship contribution."""

    envelope = require_projection_envelope(projection_envelope)
    if envelope.project_id != project_id:
        raise ProjectionContractError(
            "relationship contribution project_id must match the projection envelope"
        )
    # A None relationship records a denial; a present edge must match this contribution.
    if relationship is not None:
        if relationship.project_id != project_id:
            raise ProjectionContractError(
                "relationship contribution project_id must match the projection envelope"
            )
        if relationship.id is None:
            raise ProjectionContractError("relationship must be flushed before contribution write")
        if relationship_type != relationship.relationship_type:
            raise ProjectionContractError("relationship contribution type does not match edge type")
    contribution_key = str(contribution_key or "").strip()
    if not contribution_key:
        raise ProjectionContractError("relationship contribution_key must be nonempty")

    existing_contribution_id: uuid.UUID | None = None
    row = None
    if existing_contribution_ids_by_key is not None:
        existing_contribution_id = existing_contribution_ids_by_key.get(contribution_key)
    elif not skip_existing_lookup:
        existing_stmt = (
            select(OntologyRelationshipContribution)
            .where(col(OntologyRelationshipContribution.project_id) == project_id)
            .where(
                col(OntologyRelationshipContribution.source_asset_kind)
                == envelope.source.asset_kind.value
            )
            .where(
                col(OntologyRelationshipContribution.source_asset_id) == envelope.source.asset_id
            )
            .where(col(OntologyRelationshipContribution.write_scope) == envelope.write_scope)
            .where(col(OntologyRelationshipContribution.contribution_key) == contribution_key)
            .where(exact_branch_scope_clause(OntologyRelationshipContribution))
        )
        existing_stmt = _tenant_filter(
            existing_stmt,
            OntologyRelationshipContribution,
            envelope.tenant_id,
        )
        row = session.scalars(existing_stmt).one_or_none()
    values = relationship_contribution_values(
        project_id=project_id,
        relationship=relationship,
        contribution_key=contribution_key,
        relationship_type=relationship_type,
        from_entity_id=from_entity_id,
        to_entity_id=to_entity_id,
        relationship_properties=relationship_properties,
        source_locator=source_locator,
        source_locator_validated=source_locator_validated,
        evidence_locator=evidence_locator,
        evidence_locator_validated=evidence_locator_validated,
        evidence_summary=evidence_summary,
        projection_envelope=envelope,
        polarity=polarity,
    )
    if existing_contribution_id is not None:
        if pending_existing_updates is not None:
            update_values = {"id": existing_contribution_id, **values, "updated_at": utcnow()}
            if pending_existing_update_index is None:
                pending_existing_updates.append(update_values)
            else:
                index = pending_existing_update_index.get(existing_contribution_id)
                if index is None:
                    pending_existing_update_index[existing_contribution_id] = len(
                        pending_existing_updates
                    )
                    pending_existing_updates.append(update_values)
                else:
                    pending_existing_updates[index] = update_values
        else:
            update_stmt = (
                update(OntologyRelationshipContribution)
                .where(col(OntologyRelationshipContribution.id) == existing_contribution_id)
                .where(col(OntologyRelationshipContribution.project_id) == project_id)
                .values(**values, updated_at=utcnow())
                .execution_options(synchronize_session=False)
            )
            update_stmt = _tenant_filter(
                update_stmt,
                OntologyRelationshipContribution,
                envelope.tenant_id,
            )
            session.execute(update_stmt)
        row = OntologyRelationshipContribution(id=existing_contribution_id, **values)
    elif row is None:
        row = OntologyRelationshipContribution(**values)
        if existing_contribution_ids_by_key is not None and row.id is not None:
            existing_contribution_ids_by_key[contribution_key] = row.id
    else:
        for key, value in values.items():
            setattr(row, key, value)
        row.updated_at = utcnow()
    if existing_contribution_id is None and pending_new_contributions is not None:
        pending_new_contributions.append(row)
    elif existing_contribution_id is None:
        session.add(row)
    if flush:
        session.flush()
    return row


def persist_relationship_contribution_inserts(
    session: Session,
    contributions: Sequence[Any],
) -> int:
    if not contributions:
        return 0
    return persist_contribution_rows(session, contributions)


def flush_relationship_contribution_updates(
    session: Session,
    updates: list[dict[str, Any]],
    *,
    chunk_size: int = 5000,
) -> None:
    """Apply queued relationship contribution updates with batched ORM mappings."""

    if not updates:
        return
    del chunk_size  # the set-based writer chunks its own VALUES lists
    update_contribution_rows(session, updates)
    updates.clear()


def relationship_contribution_ids_by_key(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    projection_envelope: ProjectionEnvelope,
    contribution_keys: Iterable[str] | None = None,
) -> dict[str, uuid.UUID]:
    """Return existing contribution ids for a write scope keyed by contribution key."""

    envelope = require_projection_envelope(projection_envelope)
    normalized_keys: list[str] | None = None
    if contribution_keys is not None:
        normalized_keys = list(dict.fromkeys(key for key in contribution_keys if key))
        if not normalized_keys:
            return {}
    results: dict[str, uuid.UUID] = {}
    key_chunks: Iterable[tuple[str, ...] | None]
    if normalized_keys is None:
        key_chunks = [None]
    else:
        key_chunks = batched(normalized_keys, _RELATIONSHIP_CONTRIBUTION_LOOKUP_CHUNK_SIZE)
    for key_chunk in key_chunks:
        stmt = (
            select(
                OntologyRelationshipContribution.contribution_key,
                OntologyRelationshipContribution.id,
            )
            .where(col(OntologyRelationshipContribution.project_id) == project_id)
            .where(
                col(OntologyRelationshipContribution.source_asset_kind)
                == envelope.source.asset_kind.value
            )
            .where(
                col(OntologyRelationshipContribution.source_asset_id) == envelope.source.asset_id
            )
            .where(col(OntologyRelationshipContribution.write_scope) == envelope.write_scope)
            .where(exact_branch_scope_clause(OntologyRelationshipContribution))
        )
        if key_chunk is not None:
            stmt = stmt.where(col(OntologyRelationshipContribution.contribution_key).in_(key_chunk))
        stmt = _tenant_filter(stmt, OntologyRelationshipContribution, tenant_id)
        results.update(
            {
                contribution_key: contribution_id
                for contribution_key, contribution_id in session.execute(stmt).all()
                if contribution_key and contribution_id is not None
            }
        )
    return results


def _relationship_has_other_active_contributions(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    relationship_id: uuid.UUID,
    excluding_contribution_id: uuid.UUID,
) -> bool:
    contribution_in_scope = same_scope_sql(
        "project_branch_id", ":project_branch_id", left_table="ontology_relationship_contributions"
    )
    source_in_scope = same_scope_sql(
        "source_row.project_branch_id",
        ":project_branch_id",
        left_table="entity_tabular_contributions",
    )
    return (
        session.execute(
            text(
                f"""
                SELECT 1 FROM (
                    SELECT 1
                    FROM ontology_relationship_contributions
                    WHERE relationship_id = :relationship_id
                      AND id <> :excluding_contribution_id
                      AND project_id = :project_id
                      AND tenant_id IS NOT DISTINCT FROM :tenant_id
                      AND {contribution_in_scope}
                      AND status = :active_status
                    UNION ALL
                    SELECT 1
                    FROM tabular_relationship_assertions compact
                    JOIN entity_tabular_contributions source_row
                      ON source_row.id = compact.entity_tabular_contribution_id
                    WHERE compact.relationship_id = :relationship_id
                      AND source_row.project_id = :project_id
                      AND source_row.tenant_id IS NOT DISTINCT FROM :tenant_id
                      AND {source_in_scope}
                ) support
                LIMIT 1
                """
            ),
            {
                "relationship_id": relationship_id,
                "excluding_contribution_id": excluding_contribution_id,
                "project_id": project_id,
                "tenant_id": tenant_id,
                "project_branch_id": current_project_branch_id(),
                "active_status": RELATIONSHIP_CONTRIBUTION_STATUS_ACTIVE,
            },
        ).first()
        is not None
    )


def remove_relationship_contribution(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    contribution_id: uuid.UUID,
) -> tuple[uuid.UUID | None, bool]:
    """Remove one attributed contribution and its edge when no support remains."""

    stmt = (
        select(OntologyRelationshipContribution)
        .where(col(OntologyRelationshipContribution.id) == contribution_id)
        .where(col(OntologyRelationshipContribution.project_id) == project_id)
        .where(exact_branch_scope_clause(OntologyRelationshipContribution))
    )
    stmt = _tenant_filter(stmt, OntologyRelationshipContribution, tenant_id)
    contribution = session.scalars(stmt).one_or_none()
    if contribution is None:
        raise ProjectionContractError("relationship contribution is outside project scope")
    relationship_id = contribution.relationship_id
    delete_edge = bool(
        relationship_id
        and not _relationship_has_other_active_contributions(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            relationship_id=relationship_id,
            excluding_contribution_id=contribution.id,
        )
    )
    session.delete(contribution)
    session.flush()
    if delete_edge and relationship_id is not None:
        edge = session.get(EntityRelationship, relationship_id)
        if edge is not None:
            if edge.project_id != project_id or edge.tenant_id != tenant_id:
                raise ProjectionContractError("relationship is outside project scope")
            session.delete(edge)
            session.flush()
    return relationship_id, delete_edge


def _tenant_filter(stmt, model, tenant_id: uuid.UUID | None):
    if tenant_id is None:
        return stmt.where(col(model.tenant_id).is_(None))
    return stmt.where(col(model.tenant_id) == tenant_id)


def relationship_contribution_values(
    *,
    project_id: uuid.UUID,
    relationship: RelationshipContributionEdgeRef | None,
    contribution_key: str,
    relationship_type: str,
    from_entity_id: uuid.UUID,
    to_entity_id: uuid.UUID,
    relationship_properties: Mapping[str, Any] | None,
    evidence_locator: Mapping[str, Any] | None,
    evidence_locator_validated: bool = False,
    evidence_summary: str | None,
    source_locator: Mapping[str, Any] | None = None,
    source_locator_validated: bool = False,
    projection_envelope: ProjectionEnvelope,
    polarity: str = "asserted",
) -> dict[str, Any]:
    normalized_evidence_locator = _relationship_evidence_locator(
        projection_envelope=projection_envelope,
        evidence_locator=evidence_locator,
        evidence_locator_validated=evidence_locator_validated,
    )
    # Denials have no edge; net-polarity derivation creates one only for net assertions.
    relationship_id = relationship.id if relationship is not None else None
    projection_values = generated_entity_projection_column_values(
        projection_envelope,
        relationship_id=relationship_id,
    )
    if source_locator is not None:
        projection_values["source_locator"] = relationship_source_locator(
            projection_envelope=projection_envelope,
            source_locator=source_locator,
            source_locator_validated=source_locator_validated,
        )
    return {
        "project_id": project_id,
        "project_branch_id": projection_envelope.project_branch_id,
        "tenant_id": projection_envelope.tenant_id,
        "source_asset_kind": projection_envelope.source.asset_kind.value,
        "source_asset_id": projection_envelope.source.asset_id,
        "source_materialization_id": projection_envelope.source.materialization_id,
        "contribution_key": contribution_key,
        "relationship_type": relationship_type,
        "relationship_properties": dict(relationship_properties or {}),
        "evidence_locator": normalized_evidence_locator,
        "evidence_summary": evidence_summary,
        "from_entity_id": from_entity_id,
        "to_entity_id": to_entity_id,
        "relationship_id": relationship_id,
        "status": RELATIONSHIP_CONTRIBUTION_STATUS_ACTIVE,
        "polarity": polarity,
        **projection_values,
        "output_locator": None,
    }


def _relationship_evidence_locator(
    *,
    projection_envelope: ProjectionEnvelope,
    evidence_locator: Mapping[str, Any] | None,
    evidence_locator_validated: bool,
) -> dict[str, Any] | None:
    if evidence_locator_validated:
        if projection_envelope.source.asset_kind != AssetKind.DATATABLE:
            raise ProjectionContractError(
                "prevalidated relationship evidence locators are only supported for DataTables"
            )
        return dict(evidence_locator) if evidence_locator is not None else None
    return validate_asset_locator(
        projection_envelope.source.asset_kind,
        evidence_locator,
        role="relationship contribution evidence_locator",
    )


def relationship_source_locator(
    *,
    projection_envelope: ProjectionEnvelope,
    source_locator: Mapping[str, Any],
    source_locator_validated: bool = False,
) -> dict[str, Any] | None:
    if source_locator_validated:
        if projection_envelope.source.asset_kind != AssetKind.DATATABLE:
            raise ProjectionContractError(
                "prevalidated relationship source locators are only supported for DataTables"
            )
        return dict(source_locator)
    return validate_asset_locator(
        projection_envelope.source.asset_kind,
        source_locator,
        role="relationship source locator",
    )


__all__ = [
    "RELATIONSHIP_CONTRIBUTION_STATUS_ACTIVE",
    "RELATIONSHIP_CONTRIBUTION_STATUS_STALE",
    "create_relationship_contribution_active_key_table",
    "delete_stale_relationship_contributions",
    "delete_stale_relationship_contributions_using_active_key_table",
    "drop_relationship_contribution_active_key_table",
    "flush_relationship_contribution_updates",
    "persist_relationship_contribution_inserts",
    "relationship_contribution_ids_by_key",
    "relationship_contribution_values",
    "relationship_source_locator",
    "remove_relationship_contribution",
    "stage_relationship_contribution_active_keys",
    "upsert_relationship_contribution",
]
