"""Promote governed operation audits without retaining branch identities."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import and_, text, update
from sqlmodel import Session, col, or_, select

from backend.core.ontology.branch_visibility import (
    is_main_owned,
    is_owned_by,
    main_owned_clause,
    owned_by_clause,
)
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operation_input_snapshots import (
    OntologyOperationInputSnapshot,
)
from backend.models.knowledge.ontology_operation_type_revisions import (
    OntologyOperationTypeRevision,
)
from backend.models.knowledge.ontology_operations import (
    OntologyOperationEvent,
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.project_branches import ProjectBranch
from backend.modules.project_branches.copy_on_write import logical_resource_ids_for_branch


def remap_operation_targets(
    session: Session,
    branch: ProjectBranch,
    run: OntologyOperationRun,
    *,
    committed_entity_ids: set[uuid.UUID],
) -> None:
    """Rebase an operation run from working copies to stable Main entities."""

    target_ids = {
        parsed
        for value in [run.target_entity_id, *run.target_entity_ids]
        if (parsed := _uuid_or_none(value)) is not None
    }
    logical_ids = logical_resource_ids_for_branch(
        session,
        branch_id=branch.id,
        project_id=branch.project_id,
        resource_kind="entity",
        resource_ids=target_ids,
    )
    remapped_ids = {entity_id: logical_ids.get(entity_id, entity_id) for entity_id in target_ids}
    main_ids = set(
        session.exec(
            select(Entity.id)
            .where(col(Entity.id).in_(set(remapped_ids.values())))
            .where(Entity.project_id == branch.project_id)
            .where(main_owned_clause(Entity))
            .execution_options(include_all_project_branches=True)
        ).all()
    )
    missing_main_ids = set(remapped_ids.values()) - main_ids - committed_entity_ids
    if missing_main_ids:
        missing = ", ".join(sorted(str(value) for value in missing_main_ids))
        raise ValueError(f"ontology operation targets do not resolve to Main entities: {missing}")

    run.target_entity_id = remapped_ids[run.target_entity_id]
    run.target_entity_ids = [
        str(remapped_ids.get(parsed, parsed)) if (parsed := _uuid_or_none(value)) else str(value)
        for value in run.target_entity_ids
    ]


def promote_operation_type_dependency(
    session: Session,
    *,
    branch_id: uuid.UUID,
    run: OntologyOperationRun,
) -> None:
    """Keep the exact action definition required by a promoted audit run."""

    promote_operation_type(session, branch_id=branch_id, operation_type_id=run.operation_type_id)


def promote_operation_type(
    session: Session,
    *,
    branch_id: uuid.UUID,
    operation_type_id: uuid.UUID,
) -> None:
    """Bring a branch-created action definition a promoted row depends on to Main."""

    operation_type = session.exec(
        select(OntologyOperationTypeDefinition)
        .where(OntologyOperationTypeDefinition.id == operation_type_id)
        .execution_options(include_all_project_branches=True)
    ).first()
    if operation_type is None:
        raise ValueError(f"ontology operation type {operation_type_id} no longer exists")
    if is_main_owned(operation_type):
        return
    if not is_owned_by(operation_type, branch_id):
        raise ValueError(f"ontology operation type {operation_type_id} belongs to another branch")
    conflicting_main = session.exec(
        select(OntologyOperationTypeDefinition.id)
        .where(OntologyOperationTypeDefinition.project_id == operation_type.project_id)
        .where(OntologyOperationTypeDefinition.tenant_id == operation_type.tenant_id)
        .where(OntologyOperationTypeDefinition.name == operation_type.name)
        .where(OntologyOperationTypeDefinition.status == "active")
        .where(main_owned_clause(OntologyOperationTypeDefinition))
        .execution_options(include_all_project_branches=True)
    ).first()
    if conflicting_main is not None:
        raise ValueError(
            f"active Main ontology operation type {operation_type.name!r} already exists"
        )
    operation_type.project_branch_id = None
    session.add(operation_type)
    promote_operation_type_revisions(
        session, branch_id=branch_id, operation_type_id=operation_type.id
    )


def promote_operation_type_revisions(
    session: Session,
    *,
    branch_id: uuid.UUID,
    operation_type_id: uuid.UUID,
) -> None:
    """Relabel a promoted operation type's policy history to Main with it.

    A promoted run cites one of these revisions, and the branch purge would
    otherwise delete it.
    """

    session.exec(  # type: ignore[call-overload]
        update(OntologyOperationTypeRevision)
        .where(col(OntologyOperationTypeRevision.operation_type_id) == operation_type_id)
        .where(owned_by_clause(OntologyOperationTypeRevision, branch_id))
        .values(project_branch_id=None)
    )


def promote_operation_runs(
    session: Session,
    *,
    branch_id: uuid.UUID,
    entity_ids: dict[uuid.UUID, uuid.UUID],
    operation_type_ids: dict[uuid.UUID, uuid.UUID],
    committed_run_ids: set[uuid.UUID],
) -> set[uuid.UUID]:
    """Promote accepted successful runs and return their stable run IDs."""

    predicates = []
    if entity_ids:
        predicates.append(
            and_(
                col(OntologyOperationRun.project_branch_id) == branch_id,
                col(OntologyOperationRun.target_entity_id).in_(entity_ids),
            )
        )
    if committed_run_ids:
        # Generic resource promotion has already made explicitly committed
        # runs Main-owned; include them so their audit children follow.
        predicates.append(col(OntologyOperationRun.id).in_(committed_run_ids))
    if not predicates:
        return set()
    rows = session.exec(
        select(OntologyOperationRun)
        .where(or_(*predicates))
        .execution_options(include_all_project_branches=True)
    ).all()
    promoted: set[uuid.UUID] = set()
    for row in rows:
        if row.status != "succeeded":
            continue
        promote_operation_type_dependency(session, branch_id=branch_id, run=row)
        row.target_entity_id = entity_ids.get(row.target_entity_id, row.target_entity_id)
        row.target_entity_ids = [
            str(entity_ids.get(parsed, parsed)) if (parsed := _uuid_or_none(value)) else str(value)
            for value in row.target_entity_ids
        ]
        row.operation_type_id = operation_type_ids.get(row.operation_type_id, row.operation_type_id)
        row.project_branch_id = None
        session.add(row)
        promoted.add(row.id)
    return promoted


def promote_operation_events(
    session: Session,
    *,
    branch_id: uuid.UUID,
    operation_run_ids: set[uuid.UUID],
) -> int:
    if not operation_run_ids:
        return 0
    rows = session.exec(
        select(OntologyOperationEvent)
        .where(col(OntologyOperationEvent.project_branch_id) == branch_id)
        .where(col(OntologyOperationEvent.operation_run_id).in_(operation_run_ids))
        .execution_options(include_all_project_branches=True)
    ).all()
    for row in rows:
        row.project_branch_id = None
        session.add(row)
    return len(rows)


def promote_operation_input_snapshots(
    session: Session,
    *,
    branch_id: uuid.UUID,
    operation_run_ids: set[uuid.UUID],
) -> int:
    """Relabel the exact graph inputs of promoted runs to Main, with the runs."""

    if not operation_run_ids:
        return 0
    session.flush()
    count = session.execute(
        text("SELECT lodge_promote_operation_input_history(:branch, CAST(:runs AS uuid[]))"),
        {"branch": branch_id, "runs": sorted(operation_run_ids)},
    ).scalar_one()
    # Invalidate only ownership metadata already loaded by this transaction;
    # promotion must not reload the potentially large graph bodies.
    for row in tuple(session.identity_map.values()):
        if (
            isinstance(row, OntologyOperationInputSnapshot)
            and row.__dict__.get("operation_run_id") in operation_run_ids
        ):
            session.expire(row, ["project_branch_id"])
    return int(count)


def _uuid_or_none(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


__all__ = [
    "promote_operation_events",
    "promote_operation_input_snapshots",
    "promote_operation_runs",
    "promote_operation_type",
    "promote_operation_type_dependency",
    "promote_operation_type_revisions",
    "remap_operation_targets",
]
