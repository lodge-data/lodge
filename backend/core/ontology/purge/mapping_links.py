"""Links-only purge: remove a retired mapping's relationships and nothing else.

The full mapping purge removes everything a mapping produced, which is wrong
when the mapping still feeds records that other mappings also feed: it would
delete their resolution decisions, merge history and provenance with it. This
scope touches relationships only.

* A relationship only this mapping supports is deleted, together with the
  rows that record this mapping's support for it.
* A relationship another source also supports keeps its row. It loses this
  mapping's contribution, and its source pointer moves to a surviving source.
* Entities, entity-level tabular contributions, entity property provenance,
  resolution decisions, merge history, time series, lineage and the mapping's
  own status are left exactly as they are.
"""

from __future__ import annotations

import uuid
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Callable

from sqlalchemy import delete, or_
from sqlmodel import Session, col, select

from backend.core.ontology.purge.batching import id_batches
from backend.core.ontology.purge.dependent_targets import collect_dependent_purge_targets
from backend.core.ontology.purge.input_admission import in_worker_scope, purge_input_write
from backend.core.ontology.purge.mapping import assert_mapping_purgeable_here
from backend.core.ontology.purge.mapping_authority import (
    handoff_surviving_relationship_authority,
)
from backend.core.ontology.purge.mapping_bundles import (
    count_mapping_bundles,
    mapping_bundle_relationship_ids,
    purge_mapping_bundles,
)
from backend.core.ontology.purge.mapping_relationships import (
    MappingRelationshipProjectors,
    collect_mapping_relationship_outputs,
    relationships_supported_elsewhere,
)
from backend.core.ontology.purge.statements import (
    NO_SYNC,
    delete_ids,
    delete_ledgered_ids,
    id_in,
    tenant_filter,
    tenant_ids,
    tenant_rows,
)
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.ontology_graph_fact_proposals import OntologyGraphFactProposal
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.knowledge.tabular_relationship_assertions import (
    TabularRelationshipAssertion,
)
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
)

ProgressCallback = Callable[[str, dict[str, int]], None]


@dataclass(frozen=True)
class MappingLinkPurgeStats:
    """What a links-only purge removes, in the terms an operator reviews."""

    relationships_deleted: int = 0
    relationships_kept: int = 0
    relationship_contributions: int = 0
    relationship_bundles: int = 0
    relationship_property_provenance: int = 0
    graph_fact_proposals: int = 0

    def to_payload(self) -> dict[str, int]:
        return {
            "relationships_deleted": self.relationships_deleted,
            "relationships_kept": self.relationships_kept,
            "relationship_contributions": self.relationship_contributions,
            "relationship_bundles": self.relationship_bundles,
            "relationship_property_provenance": self.relationship_property_provenance,
            "graph_fact_proposals": self.graph_fact_proposals,
        }


def purge_tabular_mapping_links(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    dry_run: bool,
    progress_callback: ProgressCallback | None = None,
) -> MappingLinkPurgeStats:
    """Preview or remove the relationships ``mapping`` alone supports.

    ``actor_id`` is the person who requested the purge. Writes to rows an
    access rule reads run under that person's current authority.
    """

    assert_mapping_purgeable_here(mapping)
    report = progress_callback or (lambda _stage, _counts: None)
    project_id = mapping.project_id
    report("inspecting_contributions", {})

    # Relationship-level tabular rows carry a relationship and no entity.
    # Entity-level rows, including the ones compact assertions hang off, stay.
    relationship_tab_rows = tenant_rows(
        session,
        select(EntityTabularContribution.id, EntityTabularContribution.relationship_id).where(
            col(EntityTabularContribution.project_id) == project_id,
            col(EntityTabularContribution.mapping_id) == mapping.id,
            col(EntityTabularContribution.relationship_id).is_not(None),
            col(EntityTabularContribution.entity_id).is_(None),
        ),
        EntityTabularContribution,
        tenant_id,
    )
    relationship_tab_ids = [row.id for row in relationship_tab_rows]
    tabular_relationship_ids = {row.relationship_id for row in relationship_tab_rows}
    outputs = collect_mapping_relationship_outputs(
        session,
        mapping=mapping,
        tenant_id=tenant_id,
        tabular_relationship_ids=tabular_relationship_ids,
    )
    candidates = outputs.candidate_ids
    report("checking_shared_support", {"candidate_relationships": len(candidates)})

    supported_elsewhere = relationships_supported_elsewhere(
        session,
        mapping=mapping,
        tenant_id=tenant_id,
        relationship_ids=candidates,
    )
    delete_relationship_ids = sorted(candidates - supported_elsewhere, key=str)
    kept_relationship_ids = sorted(candidates & supported_elsewhere, key=str)
    provenance_conditions = []
    if delete_relationship_ids:
        provenance_conditions.append(
            id_in(col(OntologyPropertyProvenance.relationship_id), delete_relationship_ids)
        )
    if relationship_tab_ids:
        provenance_conditions.append(
            id_in(
                col(OntologyPropertyProvenance.entity_tabular_contribution_id),
                relationship_tab_ids,
            )
        )
    relationship_provenance_count = (
        len(
            tenant_ids(
                session,
                select(OntologyPropertyProvenance.id).where(
                    col(OntologyPropertyProvenance.project_id) == project_id,
                    or_(*provenance_conditions),
                ),
                OntologyPropertyProvenance,
                tenant_id,
            )
        )
        if provenance_conditions
        else 0
    )
    dependents = collect_dependent_purge_targets(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        doc_ids=[],
        table_ids=[],
        relationship_contribution_ids=outputs.contribution_ids,
        relationship_ids_to_delete=delete_relationship_ids,
        entity_ids_to_archive=[],
        candidate_entity_ids=set(),
        tenant_filter=tenant_filter,
    )
    stats = MappingLinkPurgeStats(
        relationships_deleted=len(delete_relationship_ids),
        relationships_kept=len(kept_relationship_ids),
        relationship_contributions=outputs.logical_contribution_count,
        relationship_bundles=count_mapping_bundles(session, mapping),
        relationship_property_provenance=relationship_provenance_count,
        graph_fact_proposals=len(dependents.graph_fact_proposal_ids),
    )
    report("preview_ready" if dry_run else "deleting_relationships", stats.to_payload())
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

    projectors = MappingRelationshipProjectors.for_mapping(mapping)
    with admitted("relationship", kept_relationship_ids):
        handoff_surviving_relationship_authority(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            relationship_projector=projectors.relationship,
            semantic_prefix=projectors.semantic_prefix,
            relationship_ids=kept_relationship_ids,
        )
    delete_ids(session, OntologyGraphFactProposal, dependents.graph_fact_proposal_ids)
    delete_ids(session, OntologyRelationshipContribution, outputs.contribution_ids)
    delete_ids(session, EntityTabularContribution, relationship_tab_ids)
    _delete_compact_assertions(session, mapping=mapping, tenant_id=tenant_id)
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
    with admitted("relationship", delete_relationship_ids):
        delete_ledgered_ids(
            session,
            EntityRelationship,
            delete_relationship_ids,
            project_id=project_id,
            tenant_id=tenant_id,
        )
    report("finalizing", stats.to_payload())
    return stats


def _delete_compact_assertions(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    tenant_id: uuid.UUID | None,
) -> None:
    """Drop this mapping's compact assertions, keeping the entity rows they hang off."""

    source_row_ids = tenant_ids(
        session,
        select(EntityTabularContribution.id).where(
            col(EntityTabularContribution.project_id) == mapping.project_id,
            col(EntityTabularContribution.mapping_id) == mapping.id,
        ),
        EntityTabularContribution,
        tenant_id,
    )
    for batch in id_batches(source_row_ids):
        session.execute(
            delete(TabularRelationshipAssertion).where(
                id_in(col(TabularRelationshipAssertion.entity_tabular_contribution_id), batch)
            ),
            execution_options=NO_SYNC,
        )


__all__ = ["MappingLinkPurgeStats", "purge_tabular_mapping_links"]
