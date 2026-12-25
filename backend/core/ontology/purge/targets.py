"""Direct target discovery for connector ontology purges."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import and_, or_
from sqlmodel import Session, col, select

from backend.models.assets.edges import AssetEdge
from backend.models.assets.materializations import AssetMaterialization
from backend.models.knowledge.entity_document_contributions import EntityDocumentContribution
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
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

TABULAR_ONTOLOGY_MATERIALIZATION_KIND = "tabular_ontology_mapping"


@dataclass
class DirectPurgeTargets:
    mapping_ids: list[uuid.UUID] = field(default_factory=list)
    profile_ids: list[uuid.UUID] = field(default_factory=list)
    proposal_ids: list[uuid.UUID] = field(default_factory=list)
    run_ids: list[uuid.UUID] = field(default_factory=list)
    # Contribution scans are column projections (SQLAlchemy Rows), not ORM
    # objects: a large purge touches 100K+ of these and hydrating them as
    # tracked instances dominated the runtime. Rows expose the same
    # attribute access the consumers use (.id/.entity_id/.relationship_id).
    doc_contributions: list[Any] = field(default_factory=list)
    doc_contribution_ids: list[uuid.UUID] = field(default_factory=list)
    tabular_contributions: list[Any] = field(default_factory=list)
    tabular_contribution_ids: list[uuid.UUID] = field(default_factory=list)
    entity_contributions: list[Any] = field(default_factory=list)
    entity_contribution_ids: list[uuid.UUID] = field(default_factory=list)
    relationship_contributions: list[Any] = field(default_factory=list)
    relationship_contribution_ids: list[uuid.UUID] = field(default_factory=list)
    property_provenance_ids: list[uuid.UUID] = field(default_factory=list)
    time_series_ref_ids: list[uuid.UUID] = field(default_factory=list)
    time_series_source_ref_ids: list[uuid.UUID] = field(default_factory=list)
    time_series_source_ref_coverage_ids: list[uuid.UUID] = field(default_factory=list)
    materialization_ids: list[uuid.UUID] = field(default_factory=list)
    lineage_edge_rows: list[AssetEdge] = field(default_factory=list)
    lineage_edge_ids: list[uuid.UUID] = field(default_factory=list)


def _ids(rows: list[Any]) -> list[uuid.UUID]:
    return [row.id for row in rows]


def collect_direct_purge_targets(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    doc_ids: list[uuid.UUID],
    table_ids: list[uuid.UUID],
    tenant_filter: Any,
) -> DirectPurgeTargets:
    mapping_ids: list[uuid.UUID] = []
    profile_ids: list[uuid.UUID] = []
    proposal_ids: list[uuid.UUID] = []
    run_ids: list[uuid.UUID] = []
    if table_ids:
        mapping_stmt = (
            select(TabularOntologyMapping.id)
            .where(col(TabularOntologyMapping.project_id) == project_id)
            .where(col(TabularOntologyMapping.datatable_id).in_(table_ids))
        )
        mapping_ids = list(
            session.scalars(tenant_filter(mapping_stmt, TabularOntologyMapping, tenant_id)).all()
        )
        profile_stmt = (
            select(TabularOntologyProfile.id)
            .where(col(TabularOntologyProfile.project_id) == project_id)
            .where(col(TabularOntologyProfile.datatable_id).in_(table_ids))
        )
        profile_ids = list(
            session.scalars(tenant_filter(profile_stmt, TabularOntologyProfile, tenant_id)).all()
        )
        proposal_stmt = (
            select(TabularOntologyProposal.id)
            .where(col(TabularOntologyProposal.project_id) == project_id)
            .where(col(TabularOntologyProposal.datatable_id).in_(table_ids))
        )
        proposal_ids = list(
            session.scalars(tenant_filter(proposal_stmt, TabularOntologyProposal, tenant_id)).all()
        )
        run_conditions = [col(TabularOntologyMaterializationRun.datatable_id).in_(table_ids)]
        if mapping_ids:
            run_conditions.append(
                col(TabularOntologyMaterializationRun.mapping_id).in_(mapping_ids)
            )
        run_stmt = (
            select(TabularOntologyMaterializationRun.id)
            .where(col(TabularOntologyMaterializationRun.project_id) == project_id)
            .where(or_(*run_conditions))
        )
        run_ids = list(
            session.scalars(
                tenant_filter(run_stmt, TabularOntologyMaterializationRun, tenant_id)
            ).all()
        )

    doc_contributions = []
    if doc_ids:
        # Column projection, not ORM hydration: a large purge touches
        # 100K+ contribution rows, and materializing them as tracked ORM
        # objects (identity map, instrumentation) dominated the runtime.
        # Rows expose the same attribute access the consumers use.
        doc_contrib_stmt = (
            select(
                EntityDocumentContribution.id,
                EntityDocumentContribution.entity_id,
                EntityDocumentContribution.relationship_id,
                EntityDocumentContribution.mention_count,
            )
            .where(col(EntityDocumentContribution.project_id) == project_id)
            .where(col(EntityDocumentContribution.document_id).in_(doc_ids))
        )
        doc_contributions = list(
            session.execute(
                tenant_filter(doc_contrib_stmt, EntityDocumentContribution, tenant_id)
            ).all()
        )
    doc_contribution_ids = _ids(doc_contributions)

    tabular_contributions = []
    if table_ids or mapping_ids:
        tabular_conditions = []
        if table_ids:
            tabular_conditions.append(col(EntityTabularContribution.datatable_id).in_(table_ids))
        if mapping_ids:
            tabular_conditions.append(col(EntityTabularContribution.mapping_id).in_(mapping_ids))
        tabular_contrib_stmt = (
            select(
                EntityTabularContribution.id,
                EntityTabularContribution.entity_id,
                EntityTabularContribution.relationship_id,
            )
            .where(col(EntityTabularContribution.project_id) == project_id)
            .where(or_(*tabular_conditions))
        )
        tabular_contributions = list(
            session.execute(
                tenant_filter(tabular_contrib_stmt, EntityTabularContribution, tenant_id)
            ).all()
        )
    tabular_contribution_ids = _ids(tabular_contributions)

    source_asset_conditions = []
    if doc_ids:
        source_asset_conditions.append(
            and_(
                col(OntologyEntityContribution.source_asset_kind) == AssetKind.DOCUMENT.value,
                col(OntologyEntityContribution.source_asset_id).in_(doc_ids),
            )
        )
    if table_ids:
        source_asset_conditions.append(
            and_(
                col(OntologyEntityContribution.source_asset_kind) == AssetKind.DATATABLE.value,
                col(OntologyEntityContribution.source_asset_id).in_(table_ids),
            )
        )

    entity_contributions: list[Any] = []
    if source_asset_conditions:
        entity_contribution_stmt = (
            select(
                OntologyEntityContribution.id,
                OntologyEntityContribution.canonical_entity_id,
            )
            .where(col(OntologyEntityContribution.project_id) == project_id)
            .where(or_(*source_asset_conditions))
        )
        entity_contributions = list(
            session.execute(
                tenant_filter(
                    entity_contribution_stmt,
                    OntologyEntityContribution,
                    tenant_id,
                )
            ).all()
        )
    entity_contribution_ids = _ids(entity_contributions)

    relationship_source_conditions = []
    if doc_ids:
        relationship_source_conditions.append(
            and_(
                col(OntologyRelationshipContribution.source_asset_kind) == AssetKind.DOCUMENT.value,
                col(OntologyRelationshipContribution.source_asset_id).in_(doc_ids),
            )
        )
    if table_ids:
        relationship_source_conditions.append(
            and_(
                col(OntologyRelationshipContribution.source_asset_kind)
                == AssetKind.DATATABLE.value,
                col(OntologyRelationshipContribution.source_asset_id).in_(table_ids),
            )
        )

    relationship_contributions: list[Any] = []
    if relationship_source_conditions:
        relationship_contribution_stmt = (
            select(
                OntologyRelationshipContribution.id,
                OntologyRelationshipContribution.relationship_id,
                OntologyRelationshipContribution.from_entity_id,
                OntologyRelationshipContribution.to_entity_id,
            )
            .where(col(OntologyRelationshipContribution.project_id) == project_id)
            .where(or_(*relationship_source_conditions))
        )
        relationship_contributions = list(
            session.execute(
                tenant_filter(
                    relationship_contribution_stmt,
                    OntologyRelationshipContribution,
                    tenant_id,
                )
            ).all()
        )
    relationship_contribution_ids = _ids(relationship_contributions)

    property_provenance_ids: list[uuid.UUID] = []
    property_conditions = []
    if doc_ids:
        property_conditions.append(
            and_(
                col(OntologyPropertyProvenance.source_kind) == AssetKind.DOCUMENT.value,
                col(OntologyPropertyProvenance.source_id).in_(doc_ids),
            )
        )
    if table_ids:
        property_conditions.append(
            and_(
                col(OntologyPropertyProvenance.source_kind) == AssetKind.DATATABLE.value,
                col(OntologyPropertyProvenance.source_id).in_(table_ids),
            )
        )
    if mapping_ids:
        property_conditions.append(col(OntologyPropertyProvenance.mapping_id).in_(mapping_ids))
    if doc_contribution_ids:
        property_conditions.append(
            col(OntologyPropertyProvenance.entity_document_contribution_id).in_(
                doc_contribution_ids
            )
        )
    if tabular_contribution_ids:
        property_conditions.append(
            col(OntologyPropertyProvenance.entity_tabular_contribution_id).in_(
                tabular_contribution_ids
            )
        )
    if property_conditions:
        prop_stmt = (
            select(OntologyPropertyProvenance.id)
            .where(col(OntologyPropertyProvenance.project_id) == project_id)
            .where(or_(*property_conditions))
        )
        property_provenance_ids = list(
            session.scalars(tenant_filter(prop_stmt, OntologyPropertyProvenance, tenant_id)).all()
        )

    time_series_ref_ids: list[uuid.UUID] = []
    time_series_source_ref_ids: list[uuid.UUID] = []
    time_series_source_ref_coverage_ids: list[uuid.UUID] = []
    if table_ids or mapping_ids:
        ts_conditions = []
        if table_ids:
            ts_conditions.append(col(EntityTimeSeriesPropertyRef.datatable_id).in_(table_ids))
        if mapping_ids:
            ts_conditions.append(col(EntityTimeSeriesPropertyRef.mapping_id).in_(mapping_ids))
        ts_stmt = (
            select(EntityTimeSeriesPropertyRef.id)
            .where(col(EntityTimeSeriesPropertyRef.project_id) == project_id)
            .where(or_(*ts_conditions))
        )
        time_series_ref_ids = list(
            session.scalars(tenant_filter(ts_stmt, EntityTimeSeriesPropertyRef, tenant_id)).all()
        )
        source_conditions = []
        if table_ids:
            source_conditions.append(col(EntityTimeSeriesSourceRef.datatable_id).in_(table_ids))
        if mapping_ids:
            source_conditions.append(col(EntityTimeSeriesSourceRef.mapping_id).in_(mapping_ids))
        source_stmt = (
            select(EntityTimeSeriesSourceRef.id)
            .where(col(EntityTimeSeriesSourceRef.project_id) == project_id)
            .where(or_(*source_conditions))
        )
        time_series_source_ref_ids = list(
            session.scalars(tenant_filter(source_stmt, EntityTimeSeriesSourceRef, tenant_id)).all()
        )
        coverage_stmt = (
            select(EntityTimeSeriesSourceRefCoverage.id)
            .where(col(EntityTimeSeriesSourceRefCoverage.project_id) == project_id)
            .where(col(EntityTimeSeriesSourceRefCoverage.mapping_id).in_(mapping_ids))
        )
        time_series_source_ref_coverage_ids = list(
            session.scalars(
                tenant_filter(coverage_stmt, EntityTimeSeriesSourceRefCoverage, tenant_id)
            ).all()
        )

    materialization_ids: list[uuid.UUID] = []
    if mapping_ids:
        materialization_stmt = select(AssetMaterialization.id).where(
            col(AssetMaterialization.asset_kind) == TABULAR_ONTOLOGY_MATERIALIZATION_KIND,
            col(AssetMaterialization.asset_id).in_(mapping_ids),
        )
        materialization_ids = list(
            session.scalars(
                tenant_filter(materialization_stmt, AssetMaterialization, tenant_id)
            ).all()
        )

    edge_conditions = []
    if doc_ids:
        edge_conditions.append(
            and_(
                col(AssetEdge.upstream_kind) == AssetKind.DOCUMENT.value,
                col(AssetEdge.upstream_id).in_(doc_ids),
            )
        )
    if table_ids:
        edge_conditions.append(
            and_(
                col(AssetEdge.upstream_kind) == AssetKind.DATATABLE.value,
                col(AssetEdge.upstream_id).in_(table_ids),
            )
        )
    lineage_edge_rows = []
    if edge_conditions:
        edge_stmt = select(AssetEdge).where(or_(*edge_conditions))
        lineage_edge_rows = list(
            session.scalars(tenant_filter(edge_stmt, AssetEdge, tenant_id)).all()
        )
    lineage_edge_ids = _ids(lineage_edge_rows)

    return DirectPurgeTargets(
        mapping_ids=mapping_ids,
        profile_ids=profile_ids,
        proposal_ids=proposal_ids,
        run_ids=run_ids,
        doc_contributions=doc_contributions,
        doc_contribution_ids=doc_contribution_ids,
        tabular_contributions=tabular_contributions,
        tabular_contribution_ids=tabular_contribution_ids,
        entity_contributions=entity_contributions,
        entity_contribution_ids=entity_contribution_ids,
        relationship_contributions=relationship_contributions,
        relationship_contribution_ids=relationship_contribution_ids,
        property_provenance_ids=property_provenance_ids,
        time_series_ref_ids=time_series_ref_ids,
        time_series_source_ref_ids=time_series_source_ref_ids,
        time_series_source_ref_coverage_ids=time_series_source_ref_coverage_ids,
        materialization_ids=materialization_ids,
        lineage_edge_rows=lineage_edge_rows,
        lineage_edge_ids=lineage_edge_ids,
    )
