"""Mapping-scoped ontology output purge.

Unlike connector purge, this removes one retired mapping's outputs without
touching other mappings on the same DataTable. Shared graph objects survive
whenever another document, tabular row, or projector contribution supports
them.
"""

from __future__ import annotations

import uuid
from contextlib import AbstractContextManager
from typing import Callable

from sqlalchemy import or_
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.purge.dependent_targets import collect_dependent_purge_targets
from backend.core.ontology.purge.input_admission import in_worker_scope, purge_input_write
from backend.core.ontology.purge.mapping_authority import (
    handoff_surviving_entity_authority,
    handoff_surviving_relationship_authority,
)
from backend.core.ontology.purge.mapping_bundles import (
    count_mapping_bundles,
    mapping_bundle_relationship_ids,
    purge_mapping_bundles,
)
from backend.core.ontology.purge.mapping_relationships import (
    collect_mapping_relationship_outputs,
    relationships_supported_elsewhere,
)
from backend.core.ontology.purge.remaining_support import entities_supported_elsewhere
from backend.core.ontology.purge.statements import archive_entities, delete_ledgered_ids
from backend.core.ontology.purge.statements import delete_ids as _delete_ids
from backend.core.ontology.purge.statements import id_in as _id_in
from backend.core.ontology.purge.statements import tenant_filter as _tenant_filter
from backend.core.ontology.purge.statements import tenant_ids as _ids
from backend.core.ontology.purge.statements import tenant_rows as _rows
from backend.models.assets.edges import AssetEdge
from backend.models.assets.materializations import AssetMaterialization
from backend.models.knowledge.entities import Entity, EntityRelationship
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
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    EntityTimeSeriesPropertyRef,
    TabularOntologyMapping,
)
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesPropertyDefinition,
    EntityTimeSeriesSourceRef,
    EntityTimeSeriesSourceRefCoverage,
)
from backend.modules.ontology.foreign_inbound import SOURCE_ROW_REMOVED_REASON
from backend.modules.ontology.identity_resolution.revisions.survivor_sources import (
    RemovedSource,
    unsupported_by_group,
)
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    SEMANTIC_FACT_LIFT_PROJECTOR_KEY,
    tabular_relationship_projector_id,
)
from backend.modules.ontology.resolution.helpers import (
    supersede_open_decisions_for_inactivated_entities,
)
from backend.modules.ontology.tabular_mapping.materialization.departed_properties import (
    strip_departed_mapping_properties,
)
from backend.modules.ontology.tabular_mapping.projectors.entity import (
    tabular_entity_projector_id,
)

from .mapping_stats import MappingPurgeStats

MATERIALIZATION_KIND = "tabular_ontology_mapping"
ProgressCallback = Callable[[str, dict[str, int]], None]


def assert_mapping_purgeable_here(mapping: TabularOntologyMapping) -> None:
    """Refuse a purge the selected branch cannot honestly perform."""

    if mapping.status not in {"retired", "superseded", "purged"}:
        raise ValueError("Only retired or superseded mappings can be purged")
    selected_branch = current_project_branch_id()
    if selected_branch is not None and mapping.project_branch_id != selected_branch:
        # A purge is a hard delete of entities, relationships, provenance and
        # lineage. Those outputs belong to Main, and a branch cannot delete a
        # row it inherited: every delete statement below would be silently
        # narrowed to the branch and the run would report counts for rows it
        # never touched. Copy-on-write has no answer here -- there is no such
        # thing as a working copy of a deletion of a hundred thousand rows --
        # so say so instead of lying about what happened.
        raise ValueError(
            "This mapping and its outputs belong to Main. Switch to Main to "
            "purge them; a project branch can only purge mappings it owns."
        )


def purge_tabular_mapping_outputs(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    dry_run: bool,
    progress_callback: ProgressCallback | None = None,
) -> MappingPurgeStats:
    """Preview or remove every output attributable only to ``mapping``.

    ``actor_id`` is the person who requested the purge. Writes to rows an
    access rule reads run under that person's current authority.
    """

    assert_mapping_purgeable_here(mapping)
    report = progress_callback or (lambda _stage, _counts: None)
    project_id = mapping.project_id
    projector = tabular_entity_projector_id(mapping.id)
    relationship_projector = tabular_relationship_projector_id(mapping.id)
    semantic_prefix = f"{SEMANTIC_FACT_LIFT_PROJECTOR_KEY}:{mapping.id}:"
    report("inspecting_contributions", {})

    tab_rows = _rows(
        session,
        select(
            EntityTabularContribution.id,
            EntityTabularContribution.entity_id,
            EntityTabularContribution.relationship_id,
        ).where(
            col(EntityTabularContribution.project_id) == project_id,
            col(EntityTabularContribution.mapping_id) == mapping.id,
        ),
        EntityTabularContribution,
        tenant_id,
    )
    tab_ids = [row.id for row in tab_rows]

    entity_contrib_rows = _rows(
        session,
        select(
            OntologyEntityContribution.id,
            OntologyEntityContribution.canonical_entity_id,
        ).where(
            col(OntologyEntityContribution.project_id) == project_id,
            col(OntologyEntityContribution.projector_id) == projector,
        ),
        OntologyEntityContribution,
        tenant_id,
    )
    entity_contrib_ids = [row.id for row in entity_contrib_rows]
    relationship_outputs = collect_mapping_relationship_outputs(
        session,
        mapping=mapping,
        tenant_id=tenant_id,
        tabular_relationship_ids={
            row.relationship_id for row in tab_rows if row.relationship_id is not None
        },
    )
    relationship_contrib_ids = relationship_outputs.contribution_ids

    candidate_entities = {row.entity_id for row in tab_rows if row.entity_id is not None} | {
        row.canonical_entity_id
        for row in entity_contrib_rows
        if row.canonical_entity_id is not None
    }
    # Records merged into another are archived already; they still name the
    # survivor this mapping may have been the last source of.
    produced_entities = set(candidate_entities)
    candidate_entities.update(
        _ids(
            session,
            select(Entity.id).where(
                col(Entity.project_id) == project_id,
                col(Entity.source_mapping_id) == mapping.id,
                col(Entity.archived_at).is_(None),
            ),
            Entity,
            tenant_id,
        )
    )
    if candidate_entities:
        candidate_entities = set(
            _ids(
                session,
                select(Entity.id).where(
                    col(Entity.project_id) == project_id,
                    _id_in(col(Entity.id), candidate_entities),
                    col(Entity.archived_at).is_(None),
                ),
                Entity,
                tenant_id,
            )
        )
    candidate_relationships = set(relationship_outputs.candidate_ids)
    report(
        "checking_shared_support",
        {
            "candidate_entities": len(candidate_entities),
            "candidate_relationships": len(candidate_relationships),
        },
    )

    remaining_entity_support = entities_supported_elsewhere(
        session,
        tenant_id=tenant_id,
        entity_ids=candidate_entities,
        rows=[col(EntityTabularContribution.mapping_id) != mapping.id],
        contributions=[
            or_(
                col(OntologyEntityContribution.projector_id).is_(None),
                col(OntologyEntityContribution.projector_id) != projector,
            )
        ],
    )
    archive_ids = sorted(
        unsupported_by_group(
            session,
            project_id=project_id,
            unsupported=candidate_entities - remaining_entity_support,
            produced=produced_entities,
            removed=RemovedSource(mapping_ids=(mapping.id,), edits_keep=True),
        ),
        key=str,
    )

    remaining_relationship_support = relationships_supported_elsewhere(
        session,
        mapping=mapping,
        tenant_id=tenant_id,
        relationship_ids=candidate_relationships,
    )
    relationship_delete_ids = sorted(
        candidate_relationships - remaining_relationship_support, key=str
    )
    if archive_ids:
        relationship_delete_ids = sorted(
            {
                *relationship_delete_ids,
                *_ids(
                    session,
                    select(EntityRelationship.id).where(
                        col(EntityRelationship.project_id) == project_id,
                        or_(
                            _id_in(col(EntityRelationship.from_entity_id), archive_ids),
                            _id_in(col(EntityRelationship.to_entity_id), archive_ids),
                        ),
                    ),
                    EntityRelationship,
                    tenant_id,
                ),
            },
            key=str,
        )

    property_conditions = [col(OntologyPropertyProvenance.mapping_id) == mapping.id]
    if tab_ids:
        property_conditions.append(
            col(OntologyPropertyProvenance.entity_tabular_contribution_id).in_(tab_ids)
        )
    property_ids = _ids(
        session,
        select(OntologyPropertyProvenance.id).where(
            col(OntologyPropertyProvenance.project_id) == project_id,
            or_(*property_conditions),
        ),
        OntologyPropertyProvenance,
        tenant_id,
    )
    time_series_ids = _ids(
        session,
        select(EntityTimeSeriesPropertyRef.id).where(
            col(EntityTimeSeriesPropertyRef.project_id) == project_id,
            col(EntityTimeSeriesPropertyRef.mapping_id) == mapping.id,
        ),
        EntityTimeSeriesPropertyRef,
        tenant_id,
    )
    source_ref_ids = _ids(
        session,
        select(EntityTimeSeriesSourceRef.id).where(
            col(EntityTimeSeriesSourceRef.project_id) == project_id,
            col(EntityTimeSeriesSourceRef.mapping_id) == mapping.id,
        ),
        EntityTimeSeriesSourceRef,
        tenant_id,
    )
    coverage_ids = _ids(
        session,
        select(EntityTimeSeriesSourceRefCoverage.id).where(
            col(EntityTimeSeriesSourceRefCoverage.project_id) == project_id,
            col(EntityTimeSeriesSourceRefCoverage.mapping_id) == mapping.id,
        ),
        EntityTimeSeriesSourceRefCoverage,
        tenant_id,
    )
    definition_ids = _ids(
        session,
        select(EntityTimeSeriesPropertyDefinition.id).where(
            col(EntityTimeSeriesPropertyDefinition.project_id) == project_id,
            col(EntityTimeSeriesPropertyDefinition.mapping_id) == mapping.id,
        ),
        EntityTimeSeriesPropertyDefinition,
        tenant_id,
    )
    projection_run_ids = _ids(
        session,
        select(OntologyProjectionRun.id).where(
            col(OntologyProjectionRun.project_id) == project_id,
            or_(
                col(OntologyProjectionRun.projector_id) == projector,
                col(OntologyProjectionRun.projector_id) == relationship_projector,
                col(OntologyProjectionRun.projector_id).like(f"{semantic_prefix}%"),
            ),
        ),
        OntologyProjectionRun,
        tenant_id,
    )
    materialization_ids = _ids(
        session,
        select(AssetMaterialization.id).where(
            col(AssetMaterialization.asset_kind) == MATERIALIZATION_KIND,
            col(AssetMaterialization.asset_id) == mapping.id,
        ),
        AssetMaterialization,
        tenant_id,
    )
    lineage_ids = _ids(
        session,
        select(AssetEdge.id).where(
            or_(
                (col(AssetEdge.upstream_kind) == MATERIALIZATION_KIND)
                & (col(AssetEdge.upstream_id) == mapping.id),
                (col(AssetEdge.downstream_kind) == MATERIALIZATION_KIND)
                & (col(AssetEdge.downstream_id) == mapping.id),
            )
        ),
        AssetEdge,
        tenant_id,
    )
    dependents = collect_dependent_purge_targets(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        doc_ids=[],
        table_ids=[],
        relationship_contribution_ids=relationship_contrib_ids,
        relationship_ids_to_delete=relationship_delete_ids,
        entity_ids_to_archive=archive_ids,
        candidate_entity_ids=set(archive_ids),
        tenant_filter=_tenant_filter,
    )
    stats = MappingPurgeStats(
        tabular_contributions=len(tab_ids),
        entity_contributions=len(entity_contrib_ids),
        relationship_contributions=relationship_outputs.logical_contribution_count,
        relationship_bundles=count_mapping_bundles(session, mapping),
        property_provenance=len(property_ids),
        time_series_refs=(
            len(time_series_ids) + len(source_ref_ids) + len(coverage_ids) + len(definition_ids)
        ),
        graph_fact_proposals=len(dependents.graph_fact_proposal_ids),
        projection_runs=len(projection_run_ids),
        entity_profiles=len(dependents.entity_profile_ids),
        resolution_decisions=len(dependents.resolution_decision_ids),
        merge_history=len(dependents.merge_history_ids),
        materializations=len(materialization_ids),
        lineage_edges=len(lineage_ids),
        relationships_deleted=len(relationship_delete_ids),
        entities_archived=len(archive_ids),
    )
    report("preview_ready" if dry_run else "deleting_provenance", stats.to_payload())
    if dry_run:
        return stats

    def admitted(kind: str, target_ids: list[uuid.UUID]) -> AbstractContextManager[None]:
        return purge_input_write(
            session,
            project_id=project_id,
            actor_id=actor_id,
            kind=kind,
            target_ids=target_ids,
        )

    surviving_entities = sorted(candidate_entities - set(archive_ids), key=str)
    with admitted("entity", surviving_entities):
        handoff_surviving_entity_authority(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            mapping_id=mapping.id,
            entity_ids=surviving_entities,
        )
    surviving_relationships = sorted(
        candidate_relationships - set(relationship_delete_ids), key=str
    )
    with admitted("relationship", surviving_relationships):
        handoff_surviving_relationship_authority(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            relationship_projector=relationship_projector,
            semantic_prefix=semantic_prefix,
            relationship_ids=surviving_relationships,
        )
    with admitted("asset_edge", lineage_ids):
        _delete_ids(session, AssetEdge, lineage_ids)
    _delete_ids(session, EntityTimeSeriesPropertyRef, time_series_ids)
    _delete_ids(session, EntityTimeSeriesSourceRef, source_ref_ids)
    _delete_ids(session, EntityTimeSeriesSourceRefCoverage, coverage_ids)
    _delete_ids(session, EntityTimeSeriesPropertyDefinition, definition_ids)
    _delete_ids(session, OntologyGraphFactProposal, dependents.graph_fact_proposal_ids)
    _delete_ids(session, EntityResolutionDecision, dependents.resolution_decision_ids)
    _delete_ids(session, EntityMergeHistory, dependents.merge_history_ids)
    _delete_ids(session, EntityProfile, dependents.entity_profile_ids)
    _delete_ids(session, OntologyPropertyProvenance, property_ids)
    _delete_ids(session, OntologyRelationshipContribution, relationship_contrib_ids)
    _delete_ids(session, OntologyEntityContribution, entity_contrib_ids)
    _delete_ids(session, EntityTabularContribution, tab_ids)
    # Records that outlive the mapping keep their other sources' facts only.
    with admitted("entity", surviving_entities):
        strip_departed_mapping_properties(
            session,
            mapping=mapping,
            entity_type=str((mapping.mapping_config or {}).get("entity_type") or "").strip(),
            tenant_id=tenant_id,
            entity_ids=set(surviving_entities),
            projection_run_id=None,
        )
    report("deleting_relationships", stats.to_payload())
    bundled_relationships = (
        mapping_bundle_relationship_ids(session, mapping) if stats.relationship_bundles else []
    )
    # The guard reads each bundled observation as a relationship row.
    with admitted("relationship", bundled_relationships):
        purge_mapping_bundles(
            session,
            mapping,
            checkpoint=in_worker_scope(
                lambda: report("deleting_relationships", stats.to_payload())
            ),
        )
    with admitted("relationship", relationship_delete_ids):
        delete_ledgered_ids(
            session,
            EntityRelationship,
            relationship_delete_ids,
            project_id=project_id,
            tenant_id=tenant_id,
        )
    _delete_ids(session, OntologyProjectionRun, projection_run_ids)
    report("archiving_entities", stats.to_payload())
    if archive_ids:
        with admitted("entity", archive_ids):
            archive_entities(session, project_id, {SOURCE_ROW_REMOVED_REASON: archive_ids})
        supersede_open_decisions_for_inactivated_entities(
            session,
            entity_ids=set(archive_ids),
            note="superseded because the retired mapping output was purged",
        )
    _delete_ids(session, AssetMaterialization, materialization_ids)
    mapping.status = "purged"
    session.add(mapping)
    report("finalizing", stats.to_payload())
    return stats


__all__ = [
    "MappingPurgeStats",
    "assert_mapping_purgeable_here",
    "purge_tabular_mapping_outputs",
]
