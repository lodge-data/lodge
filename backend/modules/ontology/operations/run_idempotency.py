"""Concurrency-safe idempotency gate for open ontology operations."""

from __future__ import annotations

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import exact_branch_scope_clause
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OPEN_RUN_STATUSES,
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.ontology.entity_survivors import (
    fold_targets,
    ids_answering_for,
    survivor_ids,
)
from backend.modules.ontology.operations.errors import OpenOperationRunConflict

ALLOW_PARALLEL_RUNS_POLICY_KEY = "allow_parallel_runs"


def find_open_duplicate_operation(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    target_entity: Entity,
) -> OntologyOperationRun | None:
    """Return the open run that blocks a new one for this target, or None.

    Takes the same advisory lock the assert path uses, so a caller that
    reuses the returned run is serialized against a concurrent proposer
    exactly as a caller that rejects it would be.
    """
    if bool((operation_type.approval_policy or {}).get(ALLOW_PARALLEL_RUNS_POLICY_KEY)):
        return None
    # One real-world object is one target: a run still open on an entity merged
    # into this one (or on the survivor this one was merged into) blocks a new
    # run. The lock is keyed by membership alone, never by what the caller can
    # read, so proposals on any member and on the survivor serialize.
    survivors = survivor_ids(
        session, project_id=target_entity.project_id, entity_ids=[target_entity.id]
    )
    lock_id = survivors[target_entity.id]
    survivor_id = fold_targets(
        session,
        project_id=target_entity.project_id,
        entity_ids=[target_entity.id],
        survivors=survivors,
    )[target_entity.id]
    target_ids = ids_answering_for(session, entity_id=survivor_id)
    if target_entity.id not in target_ids:
        target_ids.append(target_entity.id)
    bind = session.get_bind()
    if bind.dialect.name == "postgresql":
        lock_key = f"operation-run:{operation_type.id}:{lock_id}"
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))").bindparams(
                lock_key=lock_key
            )
        )
    return session.exec(
        select(OntologyOperationRun)
        .where(OntologyOperationRun.operation_type_id == operation_type.id)
        .where(col(OntologyOperationRun.target_entity_id).in_(target_ids))
        .where(col(OntologyOperationRun.status).in_(OPEN_RUN_STATUSES))
        .where(exact_branch_scope_clause(OntologyOperationRun))
    ).first()


def assert_no_open_duplicate_operation(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    target_entity: Entity,
) -> None:
    """Reject a second open run of the same action against the same target."""
    existing = find_open_duplicate_operation(
        session,
        operation_type=operation_type,
        target_entity=target_entity,
    )
    if existing is not None:
        raise OpenOperationRunConflict(
            run_id=existing.id,
            status=existing.status,
        )


__all__ = [
    "ALLOW_PARALLEL_RUNS_POLICY_KEY",
    "assert_no_open_duplicate_operation",
    "find_open_duplicate_operation",
]
