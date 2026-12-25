"""Read-side queries for operation types, operation runs, and events."""

from __future__ import annotations

import uuid
from collections.abc import Collection

from sqlalchemy import and_
from sqlmodel import Session, col, func, select

from backend.core.ontology.branch_scope import branch_scope_clause, current_project_branch_id
from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import (
    REVIEW_PENDING_RUN_STATUSES,
    OntologyOperationEvent,
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.ontology.entity_survivors import ids_answering_for
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.hidden_target_fields import (
    hidden_fields_refuse,
    hidden_target_fields,
)
from backend.modules.ontology.operations.object_state import (
    active_entity_type_for_entity,
    current_state_for_entity,
)
from backend.modules.ontology.operations.query_filters import admitted_operation_runs, tenant_filter
from backend.modules.ontology.operations.run_validation import names_target_states
from backend.modules.permissions.data_access.rules import AccessOperation


def _readable_target_runs(stmt, project_id: uuid.UUID, operation: AccessOperation = "read"):
    """Keep admitted runs with a target in the same project and tenant."""
    stmt = stmt.join(
        Entity,
        and_(
            col(Entity.id) == col(OntologyOperationRun.target_entity_id),
            col(Entity.project_id) == col(OntologyOperationRun.project_id),
            col(Entity.tenant_id).is_not_distinct_from(col(OntologyOperationRun.tenant_id)),
        ),
    ).where(branch_scope_clause(Entity))
    return admitted_operation_runs(stmt, project_id=project_id, operation=operation)


def list_operation_types(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    target_entity_type: str | None = None,
    include_archived: bool = False,
) -> list[OntologyOperationTypeDefinition]:
    stmt = select(OntologyOperationTypeDefinition).where(
        OntologyOperationTypeDefinition.project_id == project_id,
    )
    stmt = tenant_filter(stmt, OntologyOperationTypeDefinition, tenant_id)
    if target_entity_type:
        stmt = stmt.where(OntologyOperationTypeDefinition.target_entity_type == target_entity_type)
    if not include_archived:
        stmt = stmt.where(OntologyOperationTypeDefinition.status == "active")
    stmt = stmt.order_by(
        OntologyOperationTypeDefinition.display_name,
        OntologyOperationTypeDefinition.id,
    )
    return list(session.exec(stmt).all())


def _operator_queue_scope_clause():
    return owned_by_clause(OntologyOperationRun, current_project_branch_id())


def list_operation_runs(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    status: str | None = None,
    target_entity_id: uuid.UUID | None = None,
    limit: int = 100,
) -> list[OntologyOperationRun]:
    stmt = select(OntologyOperationRun).where(OntologyOperationRun.project_id == project_id)
    stmt = tenant_filter(stmt, OntologyOperationRun, tenant_id)
    # Approval state belongs to exactly one project branch. Main and sibling
    # queues must never surface a branch's pending operations.
    stmt = stmt.where(_operator_queue_scope_clause())
    if status:
        # Comma-separated, so one request can load a whole review queue:
        # ``pending_approval,pending_output_review``.
        statuses = [part.strip() for part in status.split(",") if part.strip()]
        stmt = stmt.where(col(OntologyOperationRun.status).in_(statuses))
    if target_entity_id:
        # Runs stay on the entity they targeted; the entity's listing also
        # shows the runs of the merged members it shows.
        stmt = stmt.where(
            col(OntologyOperationRun.target_entity_id).in_(
                ids_answering_for(session, entity_id=target_entity_id)
            )
        )
    stmt = _readable_target_runs(stmt, project_id)
    stmt = stmt.order_by(col(OntologyOperationRun.created_at).desc()).limit(limit)
    return list(session.exec(stmt).all())


def count_pending_operation_runs(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> int:
    """Cheap count of the runs waiting on a reviewer that the operator queue shows.

    Mirrors :func:`list_operation_runs`' exact branch scoping but pins status
    to the review statuses (a proposal, or an agent's output held for review)
    and returns only the ``COUNT``.
    """
    stmt = (
        select(func.count(col(OntologyOperationRun.id)))
        .where(OntologyOperationRun.project_id == project_id)
        .where(col(OntologyOperationRun.status).in_(REVIEW_PENDING_RUN_STATUSES))
        .where(_operator_queue_scope_clause())
    )
    stmt = tenant_filter(stmt, OntologyOperationRun, tenant_id)
    stmt = _readable_target_runs(stmt, project_id, "aggregate")
    return session.exec(stmt).one()


def list_operation_runs_for_pipeline_run(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    managed_pipeline_run_id: uuid.UUID | None = None,
    managed_pipeline_run_node_id: uuid.UUID | None = None,
    limit: int = 200,
) -> list[OntologyOperationRun]:
    """Operation runs a managed-pipeline run (or run node) produced.

    The global ORM boundary still applies project-branch visibility. A run id
    from another branch is not authority to expose that branch's approvals.

    At least one of ``managed_pipeline_run_id`` /
    ``managed_pipeline_run_node_id`` must be supplied so the result is bounded
    to a single run the caller is authorized to view.
    """
    if managed_pipeline_run_id is None and managed_pipeline_run_node_id is None:
        raise OperationValidationError(
            "managed_pipeline_run_id or managed_pipeline_run_node_id is required"
        )
    stmt = select(OntologyOperationRun).where(OntologyOperationRun.project_id == project_id)
    stmt = tenant_filter(stmt, OntologyOperationRun, tenant_id)
    stmt = stmt.where(_operator_queue_scope_clause())
    if managed_pipeline_run_id is not None:
        stmt = stmt.where(OntologyOperationRun.managed_pipeline_run_id == managed_pipeline_run_id)
    if managed_pipeline_run_node_id is not None:
        stmt = stmt.where(
            OntologyOperationRun.managed_pipeline_run_node_id == managed_pipeline_run_node_id
        )
    stmt = _readable_target_runs(stmt, project_id)
    stmt = stmt.order_by(col(OntologyOperationRun.created_at).desc()).limit(limit)
    return list(session.exec(stmt).all())


def operation_events_for_run(
    session: Session,
    *,
    run_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> list[OntologyOperationEvent]:
    stmt = select(OntologyOperationEvent).where(OntologyOperationEvent.operation_run_id == run_id)
    stmt = tenant_filter(stmt, OntologyOperationEvent, tenant_id)
    stmt = stmt.order_by(OntologyOperationEvent.created_at, OntologyOperationEvent.id)
    return list(session.exec(stmt).all())


def operation_type_accepts_state(
    operation_type: OntologyOperationTypeDefinition,
    current_state: str | None,
) -> bool:
    """Whether an operation's source-state gate admits the current state."""

    return current_state is not None and (
        not operation_type.allowed_source_states
        or current_state in operation_type.allowed_source_states
    )


def operation_runs_on(
    operation_type: OntologyOperationTypeDefinition,
    entity_type: EntityTypeDefinition | None,
    current_state: str | None,
    hidden_fields: Collection[str],
) -> bool:
    """Whether an action can run on a record of ``entity_type`` in ``current_state``.

    The one discovery rule every surface shares, so none advertises an action
    execution refuses. An operational record must be in an admitted state; a
    world record has no state, so only an action that names none can run.
    ``hidden_fields`` are the record's fields the caller can't see: any refuses
    an operational record, and a world record refuses the actions that use one.
    """

    if entity_type is None:
        return False
    if entity_type.stratum == STRATUM_OPERATIONAL:
        return not hidden_fields and operation_type_accepts_state(operation_type, current_state)
    return not names_target_states(operation_type) and not hidden_fields_refuse(
        operation_type, hidden_fields
    )


def approval_outcome(operation_type: OntologyOperationTypeDefinition) -> str:
    """What approving a run does, in words an agent can repeat to a person.

    The adapter alone misleads: ``noop`` means no extra step runs after the change, not
    that nothing is saved.
    """
    saved = (
        "Approving applies the change to Lodge's records. A value that came from a connected "
        "system is also saved back to that system where its connection allows edits, and the run "
        "reports whether that worked."
    )
    if operation_type.execution_adapter == "noop":
        return saved
    return f"{saved} It then runs the {operation_type.execution_adapter} step."


def available_operation_types_for_entity(
    session: Session,
    *,
    entity: Entity,
) -> list[OntologyOperationTypeDefinition]:
    """Active operation types the entity can run in its current state.

    The state gate mirrors execution (``policy_decision`` via
    ``_execute_operation_run_scoped``) exactly: empty
    ``allowed_source_states`` means ANY state - including an entity with no
    state row - and a stateless entity is evaluated at the state
    ``ensure_object_state`` would assign it (the type's initial state).
    Discovery must never advertise an operation execution rejects, and must
    advertise every operation execution accepts.
    """
    operation_types = list_operation_types(
        session,
        project_id=entity.project_id,
        tenant_id=entity.tenant_id,
        target_entity_type=entity.entity_type,
    )
    entity_type = active_entity_type_for_entity(session, entity)
    if entity_type is None:
        return []
    current_state = (
        current_state_for_entity(session, entity)
        if entity_type.stratum == STRATUM_OPERATIONAL
        else None
    )
    hidden_fields = hidden_target_fields(session, [entity.id]).get(entity.id, set())
    return [
        operation_type
        for operation_type in operation_types
        if operation_runs_on(operation_type, entity_type, current_state, hidden_fields)
    ]


def operational_rule_proposed_run_ids(
    session: Session, runs: list[OntologyOperationRun]
) -> set[uuid.UUID]:
    """Batch-load which operational-rule runs have a recorded rule firing."""
    candidates = [run for run in runs if run.proposed_by_kind == "operational_rule"]
    if not candidates:
        return set()
    from backend.models.knowledge.operational_rules import OperationalRuleFiring

    project_ids = {run.project_id for run in candidates}
    run_ids = [run.id for run in candidates]
    rows = session.exec(
        select(OperationalRuleFiring.operation_run_id).where(
            col(OperationalRuleFiring.operation_run_id).in_(run_ids),
            col(OperationalRuleFiring.project_id).in_(project_ids),
        )
    ).all()
    return {run_id for run_id in rows if run_id is not None}
