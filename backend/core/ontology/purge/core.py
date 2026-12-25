"""Ontology cleanup helpers for destructive asset purges."""

from __future__ import annotations

import uuid
from collections import defaultdict
from typing import Any, Iterable

from sqlalchemy import and_, or_, text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import same_scope_sql
from backend.core.ontology.purge.dependent_targets import collect_dependent_purge_targets
from backend.core.ontology.purge.remaining_support import (
    all_but,
    entities_left_unsupported,
    entities_supported_elsewhere,
    relationships_with_other_contributions,
)
from backend.core.ontology.purge.statements import archive_entities, delete_ledgered_ids
from backend.core.ontology.purge.statements import delete_ids as _delete_by_ids
from backend.core.ontology.purge.statements import id_in as _id_in
from backend.core.ontology.purge.statements import tenant_filter as _tenant_filter
from backend.core.ontology.purge.stats import ConnectorOntologyPurgeStats
from backend.core.ontology.purge.targets import collect_direct_purge_targets
from backend.core.ops.drain_lease import hold_drain_lease
from backend.models.assets.edges import AssetEdge
from backend.models.assets.materializations import AssetMaterialization
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_document_contributions import EntityDocumentContribution
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.entity_resolution_decisions import (
    EntityMergeHistory,
    EntityResolutionDecision,
)
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.knowledge.ontology_graph_fact_proposals import OntologyGraphFactProposal
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.knowledge.tabular_relationship_assertions import (
    TabularRelationshipAssertion,
)
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    EntityTimeSeriesPropertyRef,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
    TabularOntologyProfile,
    TabularOntologyProposal,
)
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesSourceRef,
    EntityTimeSeriesSourceRefCoverage,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.foreign_inbound import (
    SOURCE_DOCUMENT_REMOVED_REASON,
    SOURCE_ROW_REMOVED_REASON,
)
from backend.modules.ontology.identity_resolution.revisions.survivor_sources import RemovedSource
from backend.modules.ontology.resolution.helpers import (
    supersede_open_decisions_for_inactivated_entities,
)

# Relationship evidence rows share the purge target's branch owner.
_EVIDENCE_IN_SCOPE = same_scope_sql(
    "project_branch_id", ":project_branch_id", left_table="ontology_relationship_evidence"
)

TABULAR_ONTOLOGY_MATERIALIZATION_KIND = "tabular_ontology_mapping"


def _ids(rows: Iterable[Any]) -> list[uuid.UUID]:
    return [row.id for row in rows]


def purge_connector_ontology(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    document_ids: Iterable[uuid.UUID],
    document_chunk_ids: Iterable[uuid.UUID],
    datatable_ids: Iterable[uuid.UUID],
    dry_run: bool,
) -> ConnectorOntologyPurgeStats:
    """Remove ontology artifacts derived from connector-owned assets.

    Entity rows are shared graph state, so this archives entities only
    when the purged documents/tables were their last remaining
    contribution. Shared entities stay active.
    """

    doc_ids = list(document_ids)
    chunk_ids = list(document_chunk_ids)
    table_ids = list(datatable_ids)
    if dry_run:
        return _purge_connector_ontology_inner(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            doc_ids=doc_ids,
            chunk_ids=chunk_ids,
            table_ids=table_ids,
            dry_run=dry_run,
        )
    # A live purge walks every contribution of the named assets; on a large
    # table that is minutes of work whose interruption leaves a partially
    # unwound graph. Hold a drain lease so a deploy waits.
    with hold_drain_lease("purge", label=f"project={project_id} tables={len(table_ids)}"):
        return _purge_connector_ontology_inner(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            doc_ids=doc_ids,
            chunk_ids=chunk_ids,
            table_ids=table_ids,
            dry_run=dry_run,
        )


def _purge_connector_ontology_inner(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    doc_ids: list[uuid.UUID],
    chunk_ids: list[uuid.UUID],
    table_ids: list[uuid.UUID],
    dry_run: bool,
) -> ConnectorOntologyPurgeStats:
    if not doc_ids and not chunk_ids and not table_ids:
        return ConnectorOntologyPurgeStats()

    direct_targets = collect_direct_purge_targets(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        doc_ids=doc_ids,
        table_ids=table_ids,
        tenant_filter=_tenant_filter,
    )
    mapping_ids = direct_targets.mapping_ids
    profile_ids = direct_targets.profile_ids
    proposal_ids = direct_targets.proposal_ids
    run_ids = direct_targets.run_ids
    doc_contributions = direct_targets.doc_contributions
    doc_contribution_ids = direct_targets.doc_contribution_ids
    tabular_contributions = direct_targets.tabular_contributions
    tabular_contribution_ids = direct_targets.tabular_contribution_ids
    entity_contributions = direct_targets.entity_contributions
    entity_contribution_ids = direct_targets.entity_contribution_ids
    relationship_contributions = direct_targets.relationship_contributions
    relationship_contribution_ids = direct_targets.relationship_contribution_ids
    relationship_source_clauses: list[str] = []
    relationship_count_params: dict[str, Any] = {
        "project_id": project_id,
        "tenant_id": tenant_id,
        "project_branch_id": current_project_branch_id(),
    }
    if doc_ids:
        relationship_source_clauses.append(
            "(source_asset_kind = 'document' "
            "AND source_asset_id = ANY(CAST(:relationship_doc_ids AS uuid[])))"
        )
        relationship_count_params["relationship_doc_ids"] = doc_ids
    if table_ids:
        relationship_source_clauses.append(
            "(source_asset_kind = 'datatable' "
            "AND source_asset_id = ANY(CAST(:relationship_table_ids AS uuid[])))"
        )
        relationship_count_params["relationship_table_ids"] = table_ids
    logical_relationship_contribution_count = (
        int(
            session.scalar(
                text(
                    f"""
                    SELECT count(*)::bigint
                    FROM ontology_relationship_evidence
                    WHERE project_id = :project_id
                      AND tenant_id IS NOT DISTINCT FROM :tenant_id
                      AND {_EVIDENCE_IN_SCOPE}
                      AND (
                    """
                    + " OR ".join(relationship_source_clauses)
                    + ")"
                ),
                relationship_count_params,
            )
            or 0
        )
        if relationship_source_clauses
        else 0
    )
    property_provenance_ids = direct_targets.property_provenance_ids
    time_series_ref_ids = direct_targets.time_series_ref_ids
    time_series_source_ref_ids = direct_targets.time_series_source_ref_ids
    time_series_source_ref_coverage_ids = direct_targets.time_series_source_ref_coverage_ids
    materialization_ids = direct_targets.materialization_ids
    lineage_edge_rows = direct_targets.lineage_edge_rows
    lineage_edge_ids = direct_targets.lineage_edge_ids

    contribution_rows: list[EntityDocumentContribution | EntityTabularContribution] = [
        *doc_contributions,
        *tabular_contributions,
    ]
    candidate_entity_ids = {row.entity_id for row in contribution_rows if row.entity_id is not None}
    candidate_entity_ids.update(
        row.canonical_entity_id
        for row in entity_contributions
        if row.canonical_entity_id is not None
    )
    candidate_entity_ids.update(
        row.from_entity_id for row in relationship_contributions if row.from_entity_id is not None
    )
    candidate_entity_ids.update(
        row.to_entity_id for row in relationship_contributions if row.to_entity_id is not None
    )
    candidate_entity_ids.update(
        row.downstream_id
        for row in lineage_edge_rows
        if row.downstream_kind == AssetKind.ENTITY.value
    )
    candidate_relationship_ids = {
        row.relationship_id for row in contribution_rows if row.relationship_id is not None
    }
    candidate_relationship_ids.update(
        row.relationship_id for row in relationship_contributions if row.relationship_id is not None
    )
    compact_relationship_ids: set[uuid.UUID] = set()
    if tabular_contribution_ids:
        compact_relationship_ids = set(
            session.scalars(
                select(TabularRelationshipAssertion.relationship_id).where(
                    _id_in(
                        col(TabularRelationshipAssertion.entity_tabular_contribution_id),
                        tabular_contribution_ids,
                    )
                )
            ).all()
        )
        candidate_relationship_ids.update(compact_relationship_ids)
    if chunk_ids:
        rel_stmt = (
            select(EntityRelationship.id)
            .where(col(EntityRelationship.project_id) == project_id)
            .where(col(EntityRelationship.source_chunk_id).in_(chunk_ids))
        )
        source_chunk_relationship_ids = session.scalars(
            _tenant_filter(rel_stmt, EntityRelationship, tenant_id)
        ).all()
        candidate_relationship_ids.update(source_chunk_relationship_ids)
    relationship_asset_conditions = []
    if doc_ids:
        relationship_asset_conditions.append(
            and_(
                col(EntityRelationship.source_asset_kind) == AssetKind.DOCUMENT.value,
                col(EntityRelationship.source_asset_id).in_(doc_ids),
            )
        )
    if table_ids:
        relationship_asset_conditions.append(
            and_(
                col(EntityRelationship.source_asset_kind) == AssetKind.DATATABLE.value,
                col(EntityRelationship.source_asset_id).in_(table_ids),
            )
        )
    if relationship_asset_conditions:
        rel_asset_stmt = (
            select(EntityRelationship.id)
            .where(col(EntityRelationship.project_id) == project_id)
            .where(or_(*relationship_asset_conditions))
        )
        candidate_relationship_ids.update(
            session.scalars(_tenant_filter(rel_asset_stmt, EntityRelationship, tenant_id)).all()
        )

    supported_entity_ids = entities_supported_elsewhere(
        session,
        tenant_id=tenant_id,
        entity_ids=candidate_entity_ids,
        documents=all_but(EntityDocumentContribution, doc_contribution_ids),
        rows=all_but(EntityTabularContribution, tabular_contribution_ids),
        contributions=all_but(OntologyEntityContribution, entity_contribution_ids),
    )
    supported_relationship_ids = relationships_with_other_contributions(
        session,
        tenant_id=tenant_id,
        relationship_ids=candidate_relationship_ids,
        document_contribution_ids=doc_contribution_ids,
        tabular_contribution_ids=tabular_contribution_ids,
        relationship_contribution_ids=relationship_contribution_ids,
    )
    relationship_ids_to_delete = list(candidate_relationship_ids - supported_relationship_ids)

    doc_refs = {str(doc_id) for doc_id in doc_ids}
    mention_decrements: dict[uuid.UUID, int] = defaultdict(int)
    for contribution in doc_contributions:
        if contribution.entity_id is not None:
            mention_decrements[contribution.entity_id] += max(
                0,
                contribution.mention_count or 0,
            )

    unsupported = entities_left_unsupported(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_ids=candidate_entity_ids,
        supported=supported_entity_ids,
        removed=RemovedSource(
            mapping_ids=tuple(mapping_ids),
            document_ids=tuple(doc_ids),
            removed_table_ids=tuple(table_ids),
            edits_keep=True,
        ),
    )
    entity_ids_to_archive = [*unsupported.document_sourced, *unsupported.table_sourced]
    entity_rows: list[Entity] = []
    if candidate_entity_ids and doc_refs:
        # Only a document purge rewrites source_documents/mention_count,
        # so a table-only purge never pays for this hydration at all.
        mutate_stmt = (
            select(Entity)
            .where(col(Entity.project_id) == project_id)
            .where(_id_in(col(Entity.id), candidate_entity_ids))
        )
        entity_rows = list(session.scalars(_tenant_filter(mutate_stmt, Entity, tenant_id)).all())

    if entity_ids_to_archive:
        endpoint_rel_stmt = (
            select(EntityRelationship.id)
            .where(col(EntityRelationship.project_id) == project_id)
            .where(
                or_(
                    _id_in(col(EntityRelationship.from_entity_id), entity_ids_to_archive),
                    _id_in(col(EntityRelationship.to_entity_id), entity_ids_to_archive),
                )
            )
        )
        relationship_ids_to_delete = sorted(
            {
                *relationship_ids_to_delete,
                *session.scalars(
                    _tenant_filter(endpoint_rel_stmt, EntityRelationship, tenant_id)
                ).all(),
            },
            key=str,
        )

    dependent_targets = collect_dependent_purge_targets(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        doc_ids=doc_ids,
        table_ids=table_ids,
        relationship_contribution_ids=relationship_contribution_ids,
        relationship_ids_to_delete=relationship_ids_to_delete,
        entity_ids_to_archive=entity_ids_to_archive,
        candidate_entity_ids=candidate_entity_ids,
        tenant_filter=_tenant_filter,
    )
    graph_fact_proposal_ids = dependent_targets.graph_fact_proposal_ids
    projection_run_ids = dependent_targets.projection_run_ids
    entity_profile_ids = dependent_targets.entity_profile_ids
    resolution_decision_ids = dependent_targets.resolution_decision_ids
    merge_history_ids = dependent_targets.merge_history_ids

    stats = ConnectorOntologyPurgeStats(
        document_contributions=len(doc_contribution_ids),
        tabular_contributions=len(tabular_contribution_ids),
        entity_contributions=len(entity_contribution_ids),
        relationship_contributions=logical_relationship_contribution_count,
        property_provenance=len(property_provenance_ids),
        entity_profiles=len(entity_profile_ids),
        graph_fact_proposals=len(graph_fact_proposal_ids),
        projection_runs=len(projection_run_ids),
        resolution_decisions=len(resolution_decision_ids),
        merge_history=len(merge_history_ids),
        tabular_profiles=len(profile_ids),
        tabular_proposals=len(proposal_ids),
        tabular_mappings=len(mapping_ids),
        tabular_materialization_runs=len(run_ids),
        time_series_refs=(
            len(time_series_ref_ids)
            + len(time_series_source_ref_ids)
            + len(time_series_source_ref_coverage_ids)
        ),
        materializations=len(materialization_ids),
        lineage_edges=len(lineage_edge_ids),
        relationships_deleted=len(relationship_ids_to_delete),
        entities_archived=len(entity_ids_to_archive),
        entity_vector_ids=tuple(str(entity_id) for entity_id in entity_ids_to_archive),
    )
    if dry_run:
        return stats

    _delete_by_ids(session, AssetEdge, lineage_edge_ids)
    _delete_by_ids(session, EntityTimeSeriesPropertyRef, time_series_ref_ids)
    _delete_by_ids(session, EntityTimeSeriesSourceRef, time_series_source_ref_ids)
    _delete_by_ids(
        session,
        EntityTimeSeriesSourceRefCoverage,
        time_series_source_ref_coverage_ids,
    )
    _delete_by_ids(session, OntologyGraphFactProposal, graph_fact_proposal_ids)
    _delete_by_ids(session, EntityResolutionDecision, resolution_decision_ids)
    _delete_by_ids(session, EntityMergeHistory, merge_history_ids)
    _delete_by_ids(session, EntityProfile, entity_profile_ids)
    _delete_by_ids(session, OntologyPropertyProvenance, property_provenance_ids)
    _delete_by_ids(session, OntologyRelationshipContribution, relationship_contribution_ids)
    _delete_by_ids(session, OntologyEntityContribution, entity_contribution_ids)
    _delete_by_ids(session, EntityDocumentContribution, doc_contribution_ids)
    _delete_by_ids(session, EntityTabularContribution, tabular_contribution_ids)
    delete_ledgered_ids(
        session,
        EntityRelationship,
        relationship_ids_to_delete,
        project_id=project_id,
        tenant_id=tenant_id,
    )
    _delete_by_ids(session, OntologyProjectionRun, projection_run_ids)
    archive_ids = set(entity_ids_to_archive)
    for entity in entity_rows:
        source_documents = list(entity.source_documents or [])
        docs_after_purge = [doc for doc in source_documents if doc not in doc_refs]
        if docs_after_purge != source_documents:
            entity.source_documents = docs_after_purge
            entity.mention_count = max(
                0,
                (entity.mention_count or 0) - mention_decrements.get(entity.id, 0),
            )
        session.add(entity)
    # entity_rows is empty for a table purge, so this is the only path that archives there.
    archive_entities(
        session,
        project_id,
        {
            SOURCE_DOCUMENT_REMOVED_REASON: unsupported.document_sourced,
            SOURCE_ROW_REMOVED_REASON: unsupported.table_sourced,
        },
    )
    supersede_open_decisions_for_inactivated_entities(
        session,
        entity_ids=archive_ids,
        note="superseded because the entity was removed by a connector purge",
    )
    _delete_by_ids(session, AssetMaterialization, materialization_ids)
    _delete_by_ids(session, TabularOntologyMaterializationRun, run_ids)
    delete_ledgered_ids(
        session, TabularOntologyMapping, mapping_ids, project_id=project_id, tenant_id=tenant_id
    )
    _delete_by_ids(session, TabularOntologyProposal, proposal_ids)
    _delete_by_ids(session, TabularOntologyProfile, profile_ids)
    return stats


__all__ = ["ConnectorOntologyPurgeStats", "purge_connector_ontology"]
