"""Operational state changes are observable: history row plus domain event."""

from __future__ import annotations

import pytest
from sqlmodel import Session, col, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import (
    OntologyObjectState,
    OntologyObjectStateTransition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations.object_state import (
    current_state_for_entity,
    ensure_object_state,
    record_state_transition,
)

pytestmark = pytest.mark.unit


def _seed(session: Session, project: Project, name: str = "Grace Church") -> Entity:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="church",
            display_name="Church",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "drafting",
                "states": [
                    {"name": "drafting", "display_name": "Drafting"},
                    {"name": "review", "display_name": "Review"},
                ],
            },
        )
    )
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="church",
        canonical_name=name,
    )
    session.add(entity)
    session.flush()
    return entity


def _transitions(session: Session, entity: Entity) -> list[OntologyObjectStateTransition]:
    return list(
        session.exec(
            select(OntologyObjectStateTransition)
            .where(OntologyObjectStateTransition.entity_id == entity.id)
            .order_by(col(OntologyObjectStateTransition.entered_at))
        ).all()
    )


def _state_events(session: Session, entity: Entity) -> list[DomainEvent]:
    return list(
        session.exec(
            select(DomainEvent)
            .where(DomainEvent.asset_id == entity.id)
            .where(DomainEvent.verb == "ontology.object.state_changed")
            .order_by(col(DomainEvent.emitted_at))
        ).all()
    )


def test_entering_the_initial_state_is_announced_exactly_once(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    """The first link of every lifecycle has to be observable.

    An operation-created object arrives in its type's initial state. If that
    arrival were silent, the `state_entered` rule meant to pick it up could
    never fire and the chain would never start -- so initial entry is a real
    transition, recorded with no predecessor.
    """
    entity = _seed(db_session, project)
    # A real user: domain_events.actor_id is FK-constrained to users, which is
    # exactly the guarantee that makes the audit field worth recording.
    actor = admin_user.id
    row = ensure_object_state(db_session, entity, actor_kind="operation", actor_id=actor)
    db_session.flush()

    assert row.state == "drafting"
    transitions = _transitions(db_session, entity)
    assert len(transitions) == 1
    assert transitions[0].from_state is None
    assert transitions[0].to_state == "drafting"
    # Audit fields are populated, not defaulted: the model promises them and
    # every production call site now supplies what it knows.
    assert transitions[0].actor_kind == "operation"
    assert transitions[0].actor_id == actor

    events = _state_events(db_session, entity)
    assert len(events) == 1
    assert events[0].payload["from_state"] is None
    assert events[0].payload["to_state"] == "drafting"
    assert transitions[0].source_domain_event_id == events[0].id

    # Idempotent: the row already exists, so nothing is announced again.
    ensure_object_state(db_session, entity)
    db_session.flush()
    assert len(_transitions(db_session, entity)) == 1
    assert len(_state_events(db_session, entity)) == 1


def test_a_move_records_history_and_emits(db_session: Session, project: Project) -> None:
    entity = _seed(db_session, project)
    row = ensure_object_state(db_session, entity)
    db_session.flush()

    record_state_transition(
        db_session,
        object_state=row,
        entity=entity,
        to_state="review",
        actor_kind="rule",
    )
    db_session.flush()

    assert row.state == "review"
    assert row.previous_state == "drafting"
    transitions = _transitions(db_session, entity)
    assert [(t.from_state, t.to_state) for t in transitions] == [
        (None, "drafting"),
        ("drafting", "review"),
    ]
    assert transitions[-1].actor_kind == "rule"
    # state_entered_at is the dwell index and tracks the newest transition.
    assert row.state_entered_at == transitions[-1].entered_at

    events = _state_events(db_session, entity)
    assert [e.payload["to_state"] for e in events] == ["drafting", "review"]


def test_a_no_op_move_is_not_announced(db_session: Session, project: Project) -> None:
    """Re-announcing a state the object is already in would double-fire rules.

    The occurrence key cannot dedupe it either, because the entry moment
    genuinely did not change -- so the move is dropped rather than recorded.
    """
    entity = _seed(db_session, project)
    row = ensure_object_state(db_session, entity)
    db_session.flush()
    entered_at = row.state_entered_at

    record_state_transition(
        db_session,
        object_state=row,
        entity=entity,
        to_state="drafting",
        actor_kind="rule",
    )
    db_session.flush()

    assert len(_transitions(db_session, entity)) == 1
    assert len(_state_events(db_session, entity)) == 1
    assert row.state_entered_at == entered_at


def test_discovery_reads_stay_write_free(db_session: Session, project: Project) -> None:
    """`current_state_for_entity` answers without entering the machine."""
    entity = _seed(db_session, project)

    assert current_state_for_entity(db_session, entity) == "drafting"
    db_session.flush()

    assert _transitions(db_session, entity) == []
    assert _state_events(db_session, entity) == []
    assert (
        db_session.exec(
            select(OntologyObjectState).where(OntologyObjectState.entity_id == entity.id)
        ).first()
        is None
    )


def test_a_database_error_still_leaves_a_durable_failure(
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch,
) -> None:
    """A SQL error aborts the transaction; the savepoint is what saves it.

    A Python exception from an adapter leaves the transaction usable, so the
    failure record can be written after it. A *database* error does not:
    PostgreSQL aborts the whole transaction and refuses every subsequent
    statement, so without a savepoint the failure record could not be written
    at all -- the outcome would vanish exactly when it matters most.
    """
    from sqlalchemy import text as sa_text
    from sqlalchemy.exc import DatabaseError

    from backend.modules.ontology.operations import (
        create_operation_run,
        create_operation_type,
        execute_operation_run,
        run_execution,
    )

    entity = _seed(db_session, project)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="db_error",
        display_name="Database error",
        target_entity_type="church",
        approval_policy={
            "requires_approval": False,
            "allow_auto_execute": True,
            "required_role": "editor",
        },
        execution_adapter="noop",
        resulting_state="review",
        actor_id=admin_user.id,
    )
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    db_session.flush()

    def _explode(session, **_kwargs):
        # A real constraint violation, not a synthesized exception: only this
        # actually puts the transaction into the aborted state.
        session.execute(
            sa_text("INSERT INTO ontology_object_states (id) VALUES (gen_random_uuid())")
        )
        return {}

    monkeypatch.setattr(run_execution, "execute_adapter", _explode)

    with pytest.raises(DatabaseError):
        execute_operation_run(
            db_session,
            run=run,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )

    # The transaction survived, so the failure record could be written.
    assert run.status == "failed"
    assert run.error
    failures = db_session.exec(
        select(DomainEvent)
        .where(DomainEvent.verb == "ontology.operation.failed")
        .where(DomainEvent.asset_id == entity.id)
    ).all()
    assert len(failures) == 1

    # And the state never moved, because the savepoint took the effects with it.
    state = db_session.exec(
        select(OntologyObjectState).where(OntologyObjectState.entity_id == entity.id)
    ).first()
    assert state is not None and state.state == "drafting"


def test_a_late_failure_dispatches_no_success_events(
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch,
) -> None:
    """A discarded effect must not have announced itself.

    `publish_and_persist` fans out to in-process handlers synchronously. An
    event emitted inside the savepoint therefore reached handlers even when
    the savepoint later rolled its row away -- a webhook or notification from
    an operation that officially never happened. Execution now runs inside a
    deferral window, so the fan-out only happens if the work survives.
    """
    from backend.modules.events.bus import subscription
    from backend.modules.ontology.operations import (
        create_operation_run,
        create_operation_type,
        execute_operation_run,
    )

    entity = _seed(db_session, project)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="late_failure",
        display_name="Late failure",
        target_entity_type="church",
        approval_policy={
            "requires_approval": False,
            "allow_auto_execute": True,
            "required_role": "editor",
        },
        execution_adapter="noop",
        resulting_state="review",
        effect_schema={
            "version": 1,
            "effects": [
                {
                    "kind": "create_entity",
                    "entity_type": "church",
                    "canonical_name": {"literal": "Announced Too Early"},
                    "properties": {},
                },
                {
                    "kind": "create_entity",
                    "entity_type": "church",
                    "canonical_name": {"parameter": "never_supplied"},
                    "properties": {},
                },
            ],
        },
        actor_id=admin_user.id,
    )
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    db_session.flush()

    dispatched: list[str] = []
    with subscription(lambda event: dispatched.append(event.verb)):
        with pytest.raises(Exception):
            execute_operation_run(
                db_session,
                run=run,
                actor_id=admin_user.id,
                caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
            )

    # Nothing from inside the discarded savepoint reached a handler.
    assert "ontology.operation.succeeded" not in dispatched
    assert dispatched.count("ontology.object.state_changed") == 0, dispatched
    # The failure outcome is outside the savepoint, so it does dispatch.
    assert "ontology.operation.failed" in dispatched

    # And the object never moved.
    state = db_session.exec(
        select(OntologyObjectState).where(OntologyObjectState.entity_id == entity.id)
    ).first()
    assert state is not None and state.state == "drafting"


def test_nesting_a_deferral_window_does_not_dispatch_early(
    db_session: Session,
    project: Project,
) -> None:
    """An inner window must not flush the outer window's batch.

    Re-entering would hand the inner block its own batch and dispatch it on
    exit -- early, and silently, defeating exactly the guarantee the outer
    window exists to give. The outermost window owns the decision.
    """
    from backend.modules.events.bus import (
        build_domain_event,
        deferred_dispatch,
        publish_and_persist,
        subscription,
    )

    dispatched: list[str] = []
    with subscription(lambda event: dispatched.append(event.verb)):
        try:
            with deferred_dispatch():
                with deferred_dispatch():
                    entity = _seed(db_session, project)
                    publish_and_persist(
                        db_session,
                        build_domain_event(
                            verb="ontology.object.state_changed",
                            asset_kind="entity",
                            asset_id=entity.id,
                            project_id=project.id,
                            payload={},
                        ),
                    )
                # The inner window has exited; nothing may have dispatched yet.
                assert dispatched == []
                raise RuntimeError("a later stage fails")
        except RuntimeError:
            pass

    # The outer window left by exception, so the batch was dropped entirely.
    assert dispatched == []


def test_a_caught_inner_failure_does_not_leak_events_to_the_parent(
    db_session: Session,
    project: Project,
) -> None:
    """Nesting is a stack, not a no-op.

    This is exactly what operation execution does: an inner window around a
    SAVEPOINT emits, fails, and the caller catches the exception and carries
    on. If the failed window handed its events up, the outer window would
    dispatch notifications for database work that had already rolled back.
    Events that survive are merged upward; events that failed are dropped.
    """
    from backend.modules.events.bus import (
        build_domain_event,
        deferred_dispatch,
        publish_and_persist,
        subscription,
    )

    entity = _seed(db_session, project)

    def _emit(to_state: str) -> None:
        publish_and_persist(
            db_session,
            build_domain_event(
                verb="ontology.object.state_changed",
                asset_kind="entity",
                asset_id=entity.id,
                project_id=project.id,
                payload={"to_state": to_state},
            ),
        )

    dispatched: list[str] = []
    with subscription(lambda event: dispatched.append(event.payload["to_state"])):
        with deferred_dispatch():
            try:
                with deferred_dispatch():
                    _emit("rolled back")
                    raise RuntimeError("the savepoint work failed")
            except RuntimeError:
                pass
            _emit("survived")

    # Only the surviving window's event reached a handler.
    assert dispatched == ["survived"]


def test_the_materialization_wrapper_owns_the_whole_dispatch_boundary(
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    """The public entry point defers until the entire unit survives.

    Ignition emits during row persistence, but cleanup, provenance, semantic
    lifts, profile refresh, and completion all run after it and can all still
    fail. A window opened around the emitting stage alone would close on the
    next line and dispatch early. This pins the boundary to the public
    wrapper by making a later stage fail and asserting nothing was announced.
    """
    from backend.modules.events.bus import (
        build_domain_event,
        publish_and_persist,
        subscription,
    )
    from backend.modules.ontology.tabular_mapping.materialization import core

    entity = _seed(db_session, project)

    def _unit_that_ignites_then_fails(*_args, **_kwargs):
        publish_and_persist(
            db_session,
            build_domain_event(
                verb="ontology.object.state_changed",
                asset_kind="entity",
                asset_id=entity.id,
                project_id=project.id,
                payload={"to_state": "drafting", "from_state": None},
            ),
        )
        raise RuntimeError("a later materialization stage failed")

    monkeypatch.setattr(
        core, "_materialize_tabular_ontology_mapping_unit", _unit_that_ignites_then_fails
    )

    dispatched: list[str] = []
    with subscription(lambda event: dispatched.append(event.verb)):
        with pytest.raises(RuntimeError):
            core.materialize_tabular_ontology_mapping(db_session)

    assert dispatched == [], "an ignition event was announced for a rolled-back unit"
