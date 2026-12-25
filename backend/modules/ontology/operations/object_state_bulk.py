"""Set-based initial-state entry for many entities at once.

``ensure_object_state`` is the single-entity primitive: lock the entity,
look for its state row, load its type, insert, flush, announce, record. Six
round trips per object is right for an action's ``create_entity`` effect and
wrong for a materialization that just wrote fifty thousand objects. This is
the same write, in the same order, with the per-object round trips replaced
by one statement per kind:

1. one locked read of the chunk's entities (the lock ``ensure_object_state``
   takes, so a concurrent single-entity caller still serializes against it);
2. one read of which of them already carry state;
3. one INSERT of state rows, one INSERT of domain events plus their outbox
   rows, one INSERT of transition history rows.

Every object still gets exactly one ``ontology.object.state_changed`` event
with the payload ``ensure_object_state`` would have given it, because the
rules dispatcher and the map outbox read that event and must not be able to
tell which writer produced it.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Sequence

from sqlalchemy import insert
from sqlalchemy import select as sa_select
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import owner_of_label
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyObjectState,
    OntologyObjectStateTransition,
)
from backend.modules.assets.types import AssetKind
from backend.modules.events.bus import build_domain_event, publish_and_persist_many
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.merged_object_state import inherited_state_rows
from backend.modules.ontology.operations.object_state import (
    STATE_ACTOR_KINDS,
    STATE_CHANGED_VERB,
    state_change_payload,
)
from backend.modules.ontology.operations.protected_values import withheld_record_ids

#: Rows per statement. Bounded so one materialization does not build a
#: single enormous parameter list or hold every lock at once.
_CHUNK = 5_000


def enter_initial_states(
    session: Session,
    *,
    entity_ids: Sequence[uuid.UUID],
    project_id: uuid.UUID,
    initial_state: str,
    tenant_id: uuid.UUID | None = None,
    actor_kind: str = "system",
    actor_id: uuid.UUID | None = None,
) -> int:
    """Put every stateless, unarchived entity in ``entity_ids`` into ``initial_state``.

    Returns how many objects entered the state. An entity that already has a
    state row is left exactly as it is: no new row, no event, no history.
    The caller resolves ``initial_state`` from the type once; the entities
    are expected to share a type, which is what a materialization batch is.
    """
    if actor_kind not in STATE_ACTOR_KINDS:
        raise OperationValidationError(f"unknown state actor kind {actor_kind!r}")
    # Establish one global lock order across chunks. Sorting only inside each
    # chunk still permits two callers with reversed input to retain disjoint
    # first-chunk locks and deadlock when each reaches the other's chunk.
    ordered_ids = sorted(set(entity_ids))
    entered = 0
    for start in range(0, len(ordered_ids), _CHUNK):
        entered += _enter_chunk(
            session,
            chunk=ordered_ids[start : start + _CHUNK],
            project_id=project_id,
            initial_state=initial_state,
            tenant_id=tenant_id,
            actor_kind=actor_kind,
            actor_id=actor_id,
        )
    return entered


def _with_state(session: Session, entity_ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
    held = select(col(OntologyObjectState.entity_id)).where(
        col(OntologyObjectState.entity_id).in_(entity_ids)
    )
    return set(session.exec(held).all())


def _enter_chunk(
    session: Session,
    *,
    chunk: Sequence[uuid.UUID],
    project_id: uuid.UUID,
    initial_state: str,
    tenant_id: uuid.UUID | None,
    actor_kind: str,
    actor_id: uuid.UUID | None,
) -> int:
    # A record that has a state is left alone, so it is not locked either: a
    # refresh would otherwise hold every record it read until it committed,
    # and an action on any of them would wait for it.
    stateless = sorted(set(chunk) - _with_state(session, chunk))
    if not stateless:
        return 0
    # Locked in id order so two bulk writers over overlapping sets cannot
    # deadlock, and so a single-entity ``ensure_object_state`` (which locks
    # the entity before it looks for state) waits for this chunk instead of
    # racing it to the insert.
    entity_stmt = sa_select(
        col(Entity.id),
        col(Entity.tenant_id),
        col(Entity.project_id),
        col(Entity.entity_type),
        col(Entity.project_branch_id),
    ).where(
        col(Entity.id).in_(stateless),
        col(Entity.project_id) == project_id,
        col(Entity.archived_at).is_(None),
    )
    if tenant_id is not None:
        entity_stmt = entity_stmt.where(col(Entity.tenant_id) == tenant_id)
    entities = session.execute(
        entity_stmt.order_by(col(Entity.id)).with_for_update(key_share=True)
    ).all()
    if not entities:
        return 0
    # Again under the lock: an action may have entered one since.
    already = _with_state(session, [entity.id for entity in entities])
    # A survivor whose merged member holds state is already in the machine: it
    # inherits that state, so initial entry would announce a state change that
    # never happened and fire every initial-state rule again.
    already |= set(
        inherited_state_rows(
            session,
            project_id=entities[0].project_id,
            tenant_id=entities[0].tenant_id,
            entity_ids=[entity.id for entity in entities if entity.id not in already],
        )
    )
    from backend.core.middleware.principal_context import worker_system_access_active

    if not worker_system_access_active() and withheld_record_ids(
        session, AssetKind.ENTITY, [entity.id for entity in entities if entity.id not in already]
    ):
        raise OperationValidationError("Current state is unavailable")
    now = datetime.now(timezone.utc)
    scope_branch_id = current_project_branch_id()
    state_rows: list[dict[str, Any]] = []
    events: list[DomainEvent] = []
    transition_rows: list[dict[str, Any]] = []
    for entity in entities:
        if entity.id in already:
            continue
        # A merged branch's entities are Main's: their state is written as Main's.
        branch_id = (
            owner_of_label(entity.project_branch_id, table="entities", session=session)
            or scope_branch_id
        )
        state_rows.append(
            {
                "id": uuid.uuid4(),
                "created_at": now,
                "updated_at": now,
                "tenant_id": entity.tenant_id,
                "project_id": entity.project_id,
                "entity_id": entity.id,
                "entity_type": entity.entity_type,
                "state": initial_state,
                "state_context": {},
                "updated_by_operation_run_id": None,
                "state_entered_at": now,
                "previous_state": None,
                "project_branch_id": branch_id,
            }
        )
        event = build_domain_event(
            actor_id=actor_id,
            verb=STATE_CHANGED_VERB,
            asset_kind="entity",
            asset_id=entity.id,
            project_id=entity.project_id,
            tenant_id=entity.tenant_id,
            emitted_at=now,
            payload=state_change_payload(
                entity_id=entity.id,
                entity_type=entity.entity_type,
                from_state=None,
                to_state=initial_state,
                actor_kind=actor_kind,
                operation_run_id=None,
                project_branch_id=branch_id,
            ),
        )
        events.append(event)
        transition_rows.append(
            {
                "id": uuid.uuid4(),
                "created_at": now,
                "updated_at": now,
                "tenant_id": entity.tenant_id,
                "project_id": entity.project_id,
                "entity_id": entity.id,
                "entity_type": entity.entity_type,
                "from_state": None,
                "to_state": initial_state,
                "entered_at": now,
                "actor_kind": actor_kind,
                "actor_id": actor_id,
                "operation_run_id": None,
                "source_domain_event_id": event.id,
                "project_branch_id": branch_id,
            }
        )
    if not state_rows:
        return 0
    session.execute(insert(OntologyObjectState), state_rows)
    # Events before history: the transition row names the event it was
    # announced as, exactly as the single-entity path records it.
    publish_and_persist_many(session, events)
    session.execute(insert(OntologyObjectStateTransition), transition_rows)
    return len(state_rows)


__all__ = ["enter_initial_states"]
