"""Operational-state row creation, and the lock an action takes on its target."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session, col, select

from backend.core.auth.asset_capability import assets_write_denied
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import owner_of
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import OntologyObjectState
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.merged_object_state import (
    INHERITED_FROM_KEY,
    resolve_state_rows,
    state_owner,
)
from backend.modules.ontology.operations.protected_values import (
    withheld_disclosure_ids,
    withheld_record_ids,
)
from backend.modules.ontology.operations.query_filters import tenant_filter


def ensure_object_state(
    session: Session,
    entity: Entity,
    *,
    actor_kind: str = "system",
    actor_id: Any | None = None,
    operation_run_id: Any | None = None,
) -> OntologyObjectState:
    """The entity's operational-state row, created at its initial state if absent.

    The caller passes the branch working copy for inherited entities. Main and
    each branch therefore retain independent state.

    **Entering the initial state is a transition and is announced like one.**
    Creating the row silently would leave the first link of every lifecycle
    unobservable: an operation-created MessageDraft would arrive in
    ``drafting`` with no event, so the ``state_entered(drafting)`` rule meant
    to pick it up could never fire, and the chain would never start. The
    initial entry is recorded with ``from_state`` NULL -- the one transition
    with no predecessor.

    **A branch fork is not an entry.** A branch working copy with no row of
    its own is seeded from the state row of the Main entity it was forked
    from (state, ``state_entered_at``, previous state and context), silently,
    so an action allowed only from Main's state is admitted on the branch and
    the branch transition records Main's state as ``previous_state``.

    **A merge is not an entry.** A survivor with no row of its own whose
    merged member has one takes the member's state over: its row is seeded
    with that state, ``state_entered_at`` and previous state, so dwell and the
    transition history continue, and ``state_context`` records the member it
    came from under ``inherited_from_entity_id``. Nothing is announced and no
    transition row is written, because the object did not change state;
    announcing it would fire every ``state_entered`` rule for the initial
    state again. Which member wins is ``merged_object_state``'s rule.

    An entity merged into a survivor resolves to the survivor first
    (``state_owner``), so a stale reference never moves state a reader no
    longer sees.

    This is a write path by definition. Read and discovery paths use
    ``current_state_for_entity``, which stays write-free.
    """
    from backend.core.middleware.principal_context import worker_system_access_active
    from backend.modules.ontology.operations.object_state import (
        STATE_ACTOR_KINDS,
        _announce_transition,
        initial_state_for_entity,
    )

    if actor_kind not in STATE_ACTOR_KINDS:
        raise OperationValidationError(f"unknown state actor kind {actor_kind!r}")
    entity = lock_action_target(session, entity)
    if not worker_system_access_active() and entity.id in withheld_record_ids(
        session, AssetKind.ENTITY, [entity.id]
    ):
        raise OperationValidationError("Current state is unavailable")
    stmt = select(OntologyObjectState).where(OntologyObjectState.entity_id == entity.id)
    stmt = tenant_filter(stmt, OntologyObjectState, entity.tenant_id)
    existing = session.exec(stmt).first()
    if existing is not None:
        return existing
    resolved = resolve_state_rows(
        session,
        project_id=entity.project_id,
        tenant_id=entity.tenant_id,
        entity_ids=[entity.id],
    )
    inherited = resolved.rows.get(entity.id)
    if inherited is not None:
        # A state held by a member this caller may not read is not copied
        # into the survivor's own row, where it would outlive that limit.
        if not worker_system_access_active() and inherited.entity_id in withheld_disclosure_ids(
            session, entity.project_id, AssetKind.ENTITY, [inherited.entity_id]
        ):
            raise OperationValidationError("Current state is unavailable")
        # A branch working copy carries its Main origin's state forward
        # unchanged; only a merged member's state is labelled as inherited.
        state_context = dict(inherited.state_context or {})
        if inherited.entity_id != resolved.fork_origins.get(entity.id):
            state_context[INHERITED_FROM_KEY] = str(inherited.entity_id)
        row = OntologyObjectState(
            tenant_id=entity.tenant_id,
            project_id=entity.project_id,
            entity_id=entity.id,
            entity_type=entity.entity_type,
            state=inherited.state,
            state_context=state_context,
            updated_by_operation_run_id=inherited.updated_by_operation_run_id,
            state_entered_at=inherited.state_entered_at,
            previous_state=inherited.previous_state,
            project_branch_id=owner_of(entity, session) or current_project_branch_id(),
        )
        session.add(row)
        session.flush()
        return row
    initial_state = initial_state_for_entity(session, entity)
    row = OntologyObjectState(
        tenant_id=entity.tenant_id,
        project_id=entity.project_id,
        entity_id=entity.id,
        entity_type=entity.entity_type,
        state=initial_state,
        state_context={},
        project_branch_id=owner_of(entity, session) or current_project_branch_id(),
    )
    session.add(row)
    session.flush()
    _announce_transition(
        session,
        object_state=row,
        entity=entity,
        from_state=None,
        to_state=initial_state,
        entered_at=row.state_entered_at,
        actor_kind=actor_kind,
        actor_id=actor_id,
        operation_run_id=operation_run_id,
    )
    return row


def lock_action_target(session: Session, entity: Entity, *, refuse_merged: bool = False) -> Entity:
    """The record an action on ``entity`` acts on, locked for this transaction.

    A merged-away entity resolves to its survivor, which needs the caller's
    write access in its own right, unless ``refuse_merged`` asks for a
    merged-away entity to be refused instead; that check runs under the row
    lock, so a merge cannot land between it and the run's writes. Two actions on
    one record run one after the other. The lock leaves the record's key alone,
    so a refresh that only links to this record does not hold the action up.
    Shared by every action target, with or without operational states.
    """
    from backend.core.middleware.principal_context import worker_system_access_active

    # Lazy import: the access package imports ontology modules that import this one.
    from backend.modules.permissions.data_access.grant_inputs import (
        save_shares_inputs,
        share_access_inputs,
    )

    # A merged-away entity has no state of its own: a stale reference to it
    # moves its survivor's state, and the survivor's row is what comes back.
    requested_id = entity.id
    if not refuse_merged:
        entity = state_owner(session, entity)
    # The caller was admitted to the id it named. Moving the survivor's state
    # instead needs the survivor's own editor restriction to allow it.
    if (
        entity.id != requested_id
        and not worker_system_access_active()
        and assets_write_denied(session, entity.project_id, AssetKind.ENTITY, [entity.id])
    ):
        raise OperationValidationError("Current state is unavailable")
    # The record's access requirement is locked before the record, the order a
    # recalculation takes them in, so the two never wait on each other in turn.
    if save_shares_inputs("entity"):
        share_access_inputs(session, entity.project_id, "entity", [entity.id], ())
    locked_entity = session.exec(
        select(Entity)
        .where(col(Entity.id) == entity.id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    ).first()
    if locked_entity is None:
        raise OperationValidationError("operation entity became unavailable")
    if refuse_merged and state_owner(session, locked_entity).id != locked_entity.id:
        # The survivor is not named: the caller may not be able to read it.
        raise OperationValidationError(
            f"this {locked_entity.entity_type} record was merged into another record; "
            "run the action on the record it was merged into"
        )
    return locked_entity


def lock_target_state(
    session: Session,
    target: Entity,
    target_type: EntityTypeDefinition,
    *,
    actor_id: Any | None,
    operation_run_id: Any | None = None,
) -> OntologyObjectState | None:
    """Lock an action's target; return its state row, or None for a world record.

    Both kinds lock the record the same way, so actions on one record never
    interleave. Only an operational record has states; a world record never
    gets a state row. A merged-away world record is refused rather than acted
    on through its survivor: the run's effects write the record it names, so
    acting would change a record nobody sees any more. A hidden value refuses an
    operational record here, because its state could reveal it; on a world record
    ``policy_target_properties`` refuses only an action that uses that value.
    """
    if target_type.stratum == STRATUM_OPERATIONAL:
        return ensure_object_state(
            session,
            target,
            actor_kind="operation",
            actor_id=actor_id,
            operation_run_id=operation_run_id,
        )
    lock_action_target(session, target, refuse_merged=True)
    return None
