"""Checkpointed removal of superseded mappings' relationship evidence."""

import uuid
from collections.abc import Callable

from sqlmodel import Session

from backend.modules.ontology.projection.contract import ProjectionEnvelope
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    tabular_relationship_projector_id,
    tabular_relationship_write_scope,
)
from backend.modules.ontology.relationship_contributions.service import (
    delete_stale_relationship_contributions,
    delete_stale_relationship_contributions_using_active_key_table,
)
from backend.modules.ontology.tabular_mapping.materialization.cleanup_progress import (
    CleanupPageProgress,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import ProgressCallback
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundles import (
    delete_stale_relationship_bundles,
)
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch


def delete_predecessor_relationship_outputs(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    envelope: ProjectionEnvelope,
    mapping_ids: list[uuid.UUID],
    scratch: RunScratch | None,
    timings: dict[str, float],
    sink: dict[str, float] | None,
    progress: ProgressCallback | None,
    checkpoint: Callable[[], None] | None,
) -> tuple[int, int]:
    evidence_count = edge_count = 0
    for mapping_id in mapping_ids:
        edge_count += delete_stale_relationship_bundles(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            project_branch_id=envelope.project_branch_id,
            mapping_id=mapping_id,
            active_row_keys=set(),
            phase_checkpoint=checkpoint,
        )
        if scratch is None:
            evidence, edges = delete_stale_relationship_contributions(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                projector_id=tabular_relationship_projector_id(mapping_id),
                write_scope=tabular_relationship_write_scope(mapping_id),
                active_contribution_keys=(),
            )
        else:
            evidence, edges = delete_stale_relationship_contributions_using_active_key_table(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                projector_id=tabular_relationship_projector_id(mapping_id),
                write_scope=tabular_relationship_write_scope(mapping_id),
                active_key_run_id=scratch.run_id,
                active_key_generation=scratch.generation,
                active_assertion_run_id=scratch.run_id,
                delete_all_in_scope=True,
                checkpoint=checkpoint,
                page_observer=CleanupPageProgress(timings, progress, sink),
                stage_timings=timings,
            )
        evidence_count += evidence
        edge_count += edges
    return evidence_count, edge_count
