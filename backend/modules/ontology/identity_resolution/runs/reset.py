"""Destructive, worker-owned reset of project resolution state."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import delete, func, text
from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.project_branches.namespace import assert_main_branch_external_mutation
from backend.models.knowledge.entity_resolution_checkpoints import (
    EntityResolutionCheckpoint,
)
from backend.models.knowledge.entity_resolution_decisions import (
    EntityResolutionDecision,
    human_decision_sql,
)
from backend.models.knowledge.identity_resolution import (
    EntityGraphRevision,
    EntityResolutionCandidate,
    EntityResolutionRun,
)
from backend.models.knowledge.ontology_graph_fact_proposals import (
    OntologyGraphFactProposal,
)
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.ontology.graph_facts.decisions import (
    repair_accepted_graph_fact_proposal,
)
from backend.modules.ontology.identity_resolution.revisions.revisions_lifecycle_ops import (
    activate_entity_graph_revision,
)
from backend.modules.ontology.identity_resolution.runs.reset_human_decisions import (
    HumanDecisionCountMismatch,
    count_human_decisions,
    human_merge_decision_ids,
)
from backend.modules.ontology.identity_resolution.runs.reset_maintenance import (
    compact_reset_tables as _compact_reset_tables,
)
from backend.modules.ontology.identity_resolution.runs.reset_maintenance import (
    reset_checkpoint,
    where_tenant,
)
from backend.modules.ontology.identity_resolution.runs.reset_physical_merges import (
    restore_physical_merges,
)
from backend.modules.ontology.identity_resolution.specialization_relationship_import import (
    PROJECTOR_ID as M3_SPECIALIZATION_PROJECTOR_ID,
)
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_ACCEPTED,
    REVIEW_STATUS_MANUAL_ASSERTED,
)

_DELETE_BATCH_SIZE = 25_000


def reset_project_resolution_state(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    preserve_run_id: uuid.UUID,
    checkpoint: Callable[[], None] | None = None,
    discard_human_decisions: int | None = None,
) -> dict[str, Any]:
    """Return a project to its source-materialized, unresolved baseline.

    This deliberately resets every entity type in the project. Source entities,
    contributions, documents, tables, mappings, and resolution contracts remain.
    Historical run rows remain as audit records, while reusable automated
    decisions and scorer checkpoints are removed so the next cycle must
    classify every pair.

    A person's merges and cannot-links survive the reset: their decisions stay,
    and their physical merges stay applied, so the next cycle treats those
    pairs as settled. They are discarded only when ``discard_human_decisions``
    states their exact current count, the operator's separate confirmation; a
    count that no longer matches refuses the reset before anything changes.
    """

    assert_main_branch_external_mutation("project resolution reset")
    human_decisions = count_human_decisions(session, tenant_id=tenant_id, project_id=project_id)
    if discard_human_decisions is not None and discard_human_decisions != human_decisions:
        raise HumanDecisionCountMismatch(confirmed=discard_human_decisions, current=human_decisions)
    keep_human = discard_human_decisions is None
    kept_merge_decision_ids = (
        human_merge_decision_ids(session, tenant_id=tenant_id, project_id=project_id)
        if keep_human
        else set()
    )
    reset_checkpoint(checkpoint)
    baseline = session.exec(
        where_tenant(
            select(EntityGraphRevision)
            .where(col(EntityGraphRevision.project_id) == project_id)
            .where(col(EntityGraphRevision.source_kind) == "baseline")
            .order_by(col(EntityGraphRevision.revision_number).asc()),
            EntityGraphRevision,
            tenant_id,
        )
    ).first()
    if baseline is None:
        raise RuntimeError("project has no baseline graph revision to restore")

    activate_entity_graph_revision(
        session,
        revision_id=baseline.id,
        tenant_id=tenant_id,
        actor_id=actor_id,
        force=True,
    )
    reset_checkpoint(checkpoint)

    physical_merges_restored = restore_physical_merges(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        checkpoint=checkpoint,
        kept_decision_ids=kept_merge_decision_ids,
    )
    reset_checkpoint(checkpoint)
    identifier_claims_restored = _restore_orphan_identifier_claims(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
    )
    reset_checkpoint(checkpoint)

    revisions_deleted = _delete_count(
        session,
        where_tenant(
            delete(EntityGraphRevision)
            .where(col(EntityGraphRevision.project_id) == project_id)
            .where(col(EntityGraphRevision.id) != baseline.id),
            EntityGraphRevision,
            tenant_id,
        ),
    )

    proposals = list(
        session.exec(
            where_tenant(
                select(OntologyGraphFactProposal)
                .where(col(OntologyGraphFactProposal.project_id) == project_id)
                .where(
                    col(OntologyGraphFactProposal.projector_id) == M3_SPECIALIZATION_PROJECTOR_ID
                ),
                OntologyGraphFactProposal,
                tenant_id,
            )
        )
    )
    retracted_relationships = 0
    for proposal in proposals:
        reset_checkpoint(checkpoint)
        if proposal.status in {REVIEW_STATUS_ACCEPTED, REVIEW_STATUS_MANUAL_ASSERTED}:
            repair_accepted_graph_fact_proposal(
                session,
                proposal.id,
                tenant_id=tenant_id,
                project_id=project_id,
                actor_id=actor_id,
                note="Project resolution restarted from source.",
            )
            retracted_relationships += 1
        session.delete(proposal)
    session.flush()

    prior_runs = session.exec(
        where_tenant(
            select(func.count())
            .select_from(EntityResolutionRun)
            .where(col(EntityResolutionRun.project_id) == project_id)
            .where(col(EntityResolutionRun.id) != preserve_run_id),
            EntityResolutionRun,
            tenant_id,
        )
    ).one()
    # Commit the graph rollback before purging millions of audit rows. Each
    # bounded purge commit lets Postgres recycle WAL instead of requiring disk
    # for one project-sized destructive transaction.
    session.commit()
    reset_checkpoint(checkpoint)
    candidates_deleted = _delete_project_rows_in_batches(
        session,
        table_name=EntityResolutionCandidate.__tablename__,
        project_id=project_id,
        tenant_id=tenant_id,
        checkpoint=checkpoint,
    )
    decisions_deleted = _delete_project_rows_in_batches(
        session,
        table_name=EntityResolutionDecision.__tablename__,
        project_id=project_id,
        tenant_id=tenant_id,
        checkpoint=checkpoint,
        # A person's merge or cannot-link survives unless the operator
        # confirmed discarding it.
        delete_where=f"NOT {human_decision_sql()}" if keep_human else None,
    )
    checkpoint_artifacts_deleted = _delete_checkpoint_artifacts(
        tenant_id=tenant_id,
        project_id=project_id,
        checkpoint=checkpoint,
    )
    checkpoints_deleted = _delete_project_rows_in_batches(
        session,
        table_name=EntityResolutionCheckpoint.__tablename__,
        project_id=project_id,
        tenant_id=tenant_id,
        checkpoint=checkpoint,
    )
    _compact_reset_tables(session, checkpoint=checkpoint)

    return {
        "baseline_revision_id": str(baseline.id),
        "prior_runs_preserved": int(prior_runs),
        "derived_graph_revisions_deleted": revisions_deleted,
        "resolution_candidates_deleted": candidates_deleted,
        "resolution_decisions_deleted": decisions_deleted,
        "human_decisions_kept": human_decisions if keep_human else 0,
        "human_decisions_discarded": 0 if keep_human else human_decisions,
        "scorer_checkpoints_deleted": checkpoints_deleted,
        "scorer_checkpoint_artifacts_deleted": checkpoint_artifacts_deleted,
        "specialization_proposals_deleted": len(proposals),
        "specialization_relationships_retracted": retracted_relationships,
        "physical_merges_restored": physical_merges_restored,
        "identifier_claims_restored": identifier_claims_restored,
    }


def _delete_checkpoint_artifacts(
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    checkpoint: Callable[[], None] | None,
) -> int:
    """Delete manifests' blobs and any orphaned artifacts for this project."""

    storage = get_object_storage()
    prefix = f"internal/entity-resolution/checkpoints/{project_id}/"
    with tenant_scope(tenant_id):
        keys = list(storage.list(prefix=prefix))
        for key in keys:
            reset_checkpoint(checkpoint)
            storage.delete(key)
    return len(keys)


def _restore_orphan_identifier_claims(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> int:
    """Reattach claims orphaned by legacy physical merges.

    Older merge code deleted tabular contributions and let the entity foreign key
    on identifier claims fall to NULL. The claim still carries the exact source
    DataTable, mapping, and row key, so reset can restore ownership without
    guessing from names or domain-specific properties.
    """

    claim_tenant = (
        "claim.tenant_id IS NULL" if tenant_id is None else "claim.tenant_id = :tenant_id"
    )
    entity_tenant = (
        "entity.tenant_id IS NULL" if tenant_id is None else "entity.tenant_id = :tenant_id"
    )
    result = session.execute(
        text(
            f"""
            WITH matches AS (
                SELECT claim.id AS claim_id,
                       (
                           SELECT entity.id
                           FROM entities AS entity
                           WHERE entity.project_id = claim.project_id
                             AND {entity_tenant}
                             AND entity.archived_at IS NULL
                             AND entity.entity_type = claim.entity_type_name
                             AND entity.source_asset_id = claim.source_asset_id
                             AND entity.source_mapping_id::text =
                                 claim.metadata_json ->> 'mapping_id'
                             AND entity.source_identity_key =
                                 claim.source_locator ->> 'row_key'
                           ORDER BY EXISTS (
                                        SELECT 1
                                        FROM entity_tabular_contributions AS contribution
                                        WHERE contribution.entity_id = entity.id
                                    ) ASC,
                                    EXISTS (
                                        SELECT 1
                                        FROM entity_identifier_claims AS existing
                                        WHERE existing.entity_id = entity.id
                                          AND existing.revoked_at IS NULL
                                    ) ASC,
                                    (
                                        entity.projection_run_id IS NOT DISTINCT FROM
                                        claim.projection_run_id
                                    ) DESC,
                                    entity.created_at ASC,
                                    entity.id ASC
                           LIMIT 1
                       ) AS entity_id
                FROM entity_identifier_claims AS claim
                WHERE claim.project_id = :project_id
                  AND {claim_tenant}
                  AND claim.entity_id IS NULL
                  AND claim.revoked_at IS NULL
                  AND claim.source_asset_id IS NOT NULL
                  AND claim.metadata_json ->> 'mapping_id' IS NOT NULL
                  AND claim.source_locator ->> 'row_key' IS NOT NULL
            )
            UPDATE entity_identifier_claims AS claim
            SET entity_id = matches.entity_id,
                updated_at = now()
            FROM matches
            WHERE claim.id = matches.claim_id
              AND matches.entity_id IS NOT NULL
            """
        ),
        {"project_id": project_id, "tenant_id": tenant_id},
    )
    restored = _result_rowcount(result)
    session.flush()
    return restored


def _delete_project_rows_in_batches(
    session: Session,
    *,
    table_name: str,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    checkpoint: Callable[[], None] | None,
    delete_where: str | None = None,
) -> int:
    """Delete the project's rows of ``table_name`` that match ``delete_where``, if given."""

    if table_name not in {
        EntityResolutionCandidate.__tablename__,
        EntityResolutionDecision.__tablename__,
        EntityResolutionCheckpoint.__tablename__,
    }:
        raise ValueError("reset table is not allowlisted")
    tenant_clause = "tenant_id IS NULL" if tenant_id is None else "tenant_id = :tenant_id"
    if delete_where is not None:
        tenant_clause += f" AND {delete_where}"
    statement = text(
        f"""
        DELETE FROM {table_name}
        WHERE ctid IN (
            SELECT ctid
            FROM {table_name}
            WHERE project_id = :project_id AND {tenant_clause}
            LIMIT :batch_size
        )
        """
    )
    params = {
        "project_id": project_id,
        "tenant_id": tenant_id,
        "batch_size": _DELETE_BATCH_SIZE,
    }
    deleted = 0
    while True:
        reset_checkpoint(checkpoint)
        result = session.execute(statement, params)
        batch_count = _result_rowcount(result)
        deleted += batch_count
        session.commit()
        if batch_count < _DELETE_BATCH_SIZE:
            return deleted


def _delete_count(session: Session, statement: Any) -> int:
    result = session.exec(statement)
    return _result_rowcount(result)


def _result_rowcount(result: Any) -> int:
    return max(0, int(getattr(result, "rowcount", 0) or 0))


__all__ = ["reset_project_resolution_state"]
