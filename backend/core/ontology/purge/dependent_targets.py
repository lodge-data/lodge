"""Dependent target discovery for connector ontology purges."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import and_, or_
from sqlmodel import Session, col, select

from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.entity_resolution_decisions import (
    EntityMergeHistory,
    EntityResolutionDecision,
)
from backend.models.knowledge.ontology_graph_fact_proposals import OntologyGraphFactProposal
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.modules.assets import AssetKind


@dataclass
class DependentPurgeTargets:
    graph_fact_proposal_ids: list[uuid.UUID] = field(default_factory=list)
    projection_run_ids: list[uuid.UUID] = field(default_factory=list)
    entity_profile_ids: list[uuid.UUID] = field(default_factory=list)
    resolution_decision_ids: list[uuid.UUID] = field(default_factory=list)
    merge_history_ids: list[uuid.UUID] = field(default_factory=list)


def collect_dependent_purge_targets(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    doc_ids: list[uuid.UUID],
    table_ids: list[uuid.UUID],
    relationship_contribution_ids: list[uuid.UUID],
    relationship_ids_to_delete: list[uuid.UUID],
    entity_ids_to_archive: list[uuid.UUID],
    candidate_entity_ids: set[uuid.UUID],
    tenant_filter: Any,
) -> DependentPurgeTargets:
    graph_fact_proposal_conditions = []
    if doc_ids:
        graph_fact_proposal_conditions.append(
            and_(
                col(OntologyGraphFactProposal.source_asset_kind) == AssetKind.DOCUMENT.value,
                col(OntologyGraphFactProposal.source_asset_id).in_(doc_ids),
            )
        )
    if table_ids:
        graph_fact_proposal_conditions.append(
            and_(
                col(OntologyGraphFactProposal.source_asset_kind) == AssetKind.DATATABLE.value,
                col(OntologyGraphFactProposal.source_asset_id).in_(table_ids),
            )
        )
    if relationship_contribution_ids:
        graph_fact_proposal_conditions.append(
            col(OntologyGraphFactProposal.relationship_contribution_id).in_(
                relationship_contribution_ids
            )
        )
    if relationship_ids_to_delete:
        graph_fact_proposal_conditions.append(
            col(OntologyGraphFactProposal.relationship_id).in_(relationship_ids_to_delete)
        )
    if entity_ids_to_archive:
        graph_fact_proposal_conditions.append(
            col(OntologyGraphFactProposal.target_entity_id).in_(entity_ids_to_archive)
        )
        graph_fact_proposal_conditions.append(
            col(OntologyGraphFactProposal.from_entity_id).in_(entity_ids_to_archive)
        )
        graph_fact_proposal_conditions.append(
            col(OntologyGraphFactProposal.to_entity_id).in_(entity_ids_to_archive)
        )
    graph_fact_proposal_ids: list[uuid.UUID] = []
    if graph_fact_proposal_conditions:
        graph_fact_proposal_stmt = (
            select(OntologyGraphFactProposal.id)
            .where(col(OntologyGraphFactProposal.project_id) == project_id)
            .where(or_(*graph_fact_proposal_conditions))
        )
        graph_fact_proposal_ids = list(
            session.scalars(
                tenant_filter(
                    graph_fact_proposal_stmt,
                    OntologyGraphFactProposal,
                    tenant_id,
                )
            ).all()
        )

    projection_run_conditions = []
    if doc_ids:
        projection_run_conditions.append(
            and_(
                col(OntologyProjectionRun.source_asset_kind) == AssetKind.DOCUMENT.value,
                col(OntologyProjectionRun.source_asset_id).in_(doc_ids),
            )
        )
    if table_ids:
        projection_run_conditions.append(
            and_(
                col(OntologyProjectionRun.source_asset_kind) == AssetKind.DATATABLE.value,
                col(OntologyProjectionRun.source_asset_id).in_(table_ids),
            )
        )
    projection_run_ids: list[uuid.UUID] = []
    if projection_run_conditions:
        projection_run_stmt = (
            select(OntologyProjectionRun.id)
            .where(col(OntologyProjectionRun.project_id) == project_id)
            .where(or_(*projection_run_conditions))
        )
        projection_run_ids = list(
            session.scalars(
                tenant_filter(
                    projection_run_stmt,
                    OntologyProjectionRun,
                    tenant_id,
                )
            ).all()
        )

    entity_profile_ids: list[uuid.UUID] = []
    if candidate_entity_ids:
        entity_profile_stmt = (
            select(EntityProfile.id)
            .where(col(EntityProfile.project_id) == project_id)
            .where(col(EntityProfile.entity_id).in_(candidate_entity_ids))
        )
        entity_profile_ids = list(
            session.scalars(tenant_filter(entity_profile_stmt, EntityProfile, tenant_id)).all()
        )

    resolution_decision_ids: list[uuid.UUID] = []
    merge_history_ids: list[uuid.UUID] = []
    if entity_ids_to_archive:
        resolution_decision_stmt = (
            select(EntityResolutionDecision.id)
            .where(col(EntityResolutionDecision.project_id) == project_id)
            .where(
                or_(
                    col(EntityResolutionDecision.source_entity_id).in_(entity_ids_to_archive),
                    col(EntityResolutionDecision.candidate_entity_id).in_(entity_ids_to_archive),
                    col(EntityResolutionDecision.winner_entity_id).in_(entity_ids_to_archive),
                    col(EntityResolutionDecision.retired_entity_id).in_(entity_ids_to_archive),
                )
            )
        )
        resolution_decision_ids = list(
            session.scalars(
                tenant_filter(
                    resolution_decision_stmt,
                    EntityResolutionDecision,
                    tenant_id,
                )
            ).all()
        )
        merge_history_stmt = (
            select(EntityMergeHistory.id)
            .where(col(EntityMergeHistory.project_id) == project_id)
            .where(
                or_(
                    col(EntityMergeHistory.keeper_entity_id).in_(entity_ids_to_archive),
                    col(EntityMergeHistory.retired_entity_id).in_(entity_ids_to_archive),
                )
            )
        )
        merge_history_ids = list(
            session.scalars(tenant_filter(merge_history_stmt, EntityMergeHistory, tenant_id)).all()
        )

    return DependentPurgeTargets(
        graph_fact_proposal_ids=graph_fact_proposal_ids,
        projection_run_ids=projection_run_ids,
        entity_profile_ids=entity_profile_ids,
        resolution_decision_ids=resolution_decision_ids,
        merge_history_ids=merge_history_ids,
    )
