"""Materialized operational objects must arrive with a state, and the bulk
setter must not force the caller to enumerate uuids."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.events.domain_events import DomainEvent
from backend.models.events.operational_map_events import OperationalMapEvent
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
from backend.modules.events.bus import deferred_dispatch, subscription
from backend.modules.ontology.operations import object_state_bulk
from backend.modules.ontology.operations.object_state import (
    ensure_object_state,
    record_state_transition,
)
from backend.modules.ontology.tabular_mapping.materialization.state_ignition import (
    initialize_operational_states,
)

pytestmark = pytest.mark.unit


def _type(
    session: Session, project: Project, name: str, *, config: dict | None
) -> EntityTypeDefinition:
    row = EntityTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        display_name=name.title(),
        stratum=STRATUM_OPERATIONAL if config else "world",
        operational_config=config or {},
    )
    session.add(row)
    session.commit()
    return row


def _entity(session: Session, project: Project, entity_type: str, name: str) -> Entity:
    row = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        properties={},
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def _states(session: Session, entity_id) -> list[OntologyObjectState]:
    return list(
        session.exec(
            select(OntologyObjectState).where(col(OntologyObjectState.entity_id) == entity_id)
        ).all()
    )


CONFIG = {
    "enabled": True,
    "initial_state": "not_contacted",
    "states": [
        {"name": "not_contacted", "display_name": "Not contacted"},
        {"name": "contacted", "display_name": "Contacted"},
    ],
}


def test_materialized_objects_enter_their_initial_state(
    db_session: Session, project: Project
) -> None:
    """The ignition. Without it the object is inert: no state_entered rule can
    fire for it and nothing is watching it."""
    _type(db_session, project, "outreach_thread", config=CONFIG)
    a = _entity(db_session, project, "outreach_thread", "Thread A")
    b = _entity(db_session, project, "outreach_thread", "Thread B")

    ignited = initialize_operational_states(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="outreach_thread",
        entity_ids=[a.id, b.id],
    )

    assert ignited == 2
    assert _states(db_session, a.id)[0].state == "not_contacted"
    assert _states(db_session, b.id)[0].state == "not_contacted"


def test_ignition_is_idempotent(db_session: Session, project: Project) -> None:
    """Re-materializing the same table must not re-fire the lifecycle."""
    _type(db_session, project, "outreach_thread", config=CONFIG)
    a = _entity(db_session, project, "outreach_thread", "Thread A")

    first = initialize_operational_states(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="outreach_thread",
        entity_ids=[a.id],
    )
    second = initialize_operational_states(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="outreach_thread",
        entity_ids=[a.id],
    )

    assert (first, second) == (1, 0)
    assert len(_states(db_session, a.id)) == 1


def test_a_type_with_no_state_machine_is_left_alone(db_session: Session, project: Project) -> None:
    """The prospect_candidacy case: no declared states, so there is no state
    to assign. Inventing one is worse than leaving the object stateless."""
    _type(db_session, project, "prospect_candidacy", config={"enabled": True})
    a = _entity(db_session, project, "prospect_candidacy", "Candidate A")

    ignited = initialize_operational_states(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="prospect_candidacy",
        entity_ids=[a.id],
    )

    assert ignited == 0
    assert _states(db_session, a.id) == []


def test_a_world_type_is_left_alone(db_session: Session, project: Project) -> None:
    _type(db_session, project, "company", config=None)
    a = _entity(db_session, project, "company", "Acme")

    ignited = initialize_operational_states(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="company",
        entity_ids=[a.id],
    )

    assert ignited == 0
    assert _states(db_session, a.id) == []


def _transitions(session: Session, entity_id) -> list[OntologyObjectStateTransition]:
    return list(
        session.exec(
            select(OntologyObjectStateTransition).where(
                col(OntologyObjectStateTransition.entity_id) == entity_id
            )
        ).all()
    )


def _events(session: Session, entity_id) -> list[DomainEvent]:
    return list(
        session.exec(
            select(DomainEvent).where(
                col(DomainEvent.asset_id) == entity_id,
                col(DomainEvent.verb) == "ontology.object.state_changed",
            )
        ).all()
    )


def _outbox(session: Session, event_id) -> list[OperationalMapEvent]:
    return list(
        session.exec(
            select(OperationalMapEvent).where(col(OperationalMapEvent.domain_event_id) == event_id)
        ).all()
    )


def _ignite(session: Session, project: Project, entity_ids: list) -> int:
    return initialize_operational_states(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="outreach_thread",
        entity_ids=entity_ids,
    )


class TestBulkEntryMatchesSingleEntityEntry:
    """The bulk primitive must be indistinguishable from ``ensure_object_state``.

    Twin entities enter their initial state through each path; every row the
    single-entity path writes (state, transition history, domain event, map
    outbox) must exist for the bulk twin with the same content, minus the
    columns that identify the row itself.
    """

    def test_state_history_event_and_outbox_rows_match(
        self, db_session: Session, project: Project
    ) -> None:
        _type(db_session, project, "outreach_thread", config=CONFIG)
        single = _entity(db_session, project, "outreach_thread", "Single")
        bulk = _entity(db_session, project, "outreach_thread", "Bulk")

        ensure_object_state(db_session, single)
        assert _ignite(db_session, project, [bulk.id]) == 1
        db_session.commit()

        def _state_shape(row: OntologyObjectState) -> dict:
            return {
                "tenant_id": row.tenant_id,
                "project_id": row.project_id,
                "entity_type": row.entity_type,
                "state": row.state,
                "state_context": row.state_context,
                "previous_state": row.previous_state,
                "updated_by_operation_run_id": row.updated_by_operation_run_id,
                "project_branch_id": row.project_branch_id,
            }

        (single_state,) = _states(db_session, single.id)
        (bulk_state,) = _states(db_session, bulk.id)
        assert _state_shape(bulk_state) == _state_shape(single_state)
        assert bulk_state.state_entered_at is not None

        (single_event,) = _events(db_session, single.id)
        (bulk_event,) = _events(db_session, bulk.id)

        def _event_shape(event: DomainEvent, entity_id) -> dict:
            payload = dict(event.payload)
            assert payload.pop("entity_id") == str(entity_id)
            return {
                "actor_id": event.actor_id,
                "asset_kind": event.asset_kind,
                "project_id": event.project_id,
                "project_branch_id": event.project_branch_id,
                "tenant_id": event.tenant_id,
                "payload": payload,
            }

        assert _event_shape(bulk_event, bulk.id) == _event_shape(single_event, single.id)
        assert bulk_event.payload["from_state"] is None
        assert bulk_event.payload["to_state"] == "not_contacted"

        def _transition_shape(row: OntologyObjectStateTransition) -> dict:
            return {
                "tenant_id": row.tenant_id,
                "project_id": row.project_id,
                "entity_type": row.entity_type,
                "from_state": row.from_state,
                "to_state": row.to_state,
                "actor_kind": row.actor_kind,
                "actor_id": row.actor_id,
                "operation_run_id": row.operation_run_id,
                "project_branch_id": row.project_branch_id,
            }

        (single_transition,), (bulk_transition,) = (
            _transitions(db_session, single.id),
            _transitions(db_session, bulk.id),
        )
        assert _transition_shape(bulk_transition) == _transition_shape(single_transition)
        assert bulk_transition.source_domain_event_id == bulk_event.id
        assert bulk_transition.entered_at == bulk_state.state_entered_at

        (single_outbox,), (bulk_outbox,) = (
            _outbox(db_session, single_event.id),
            _outbox(db_session, bulk_event.id),
        )
        assert (bulk_outbox.topics, bulk_outbox.project_id, bulk_outbox.tenant_id) == (
            single_outbox.topics,
            single_outbox.project_id,
            single_outbox.tenant_id,
        )
        assert bulk_outbox.sequence > single_outbox.sequence

    def test_every_object_is_announced_exactly_once(
        self, db_session: Session, project: Project
    ) -> None:
        _type(db_session, project, "outreach_thread", config=CONFIG)
        made = [_entity(db_session, project, "outreach_thread", f"Thread {i}") for i in range(7)]
        seen: list[DomainEvent] = []

        with subscription(seen.append):
            with deferred_dispatch():
                assert _ignite(db_session, project, [row.id for row in made]) == 7
                # Deferred like every other emitter: nothing fans out until
                # the enclosing work commits to happening.
                assert seen == []
        assert sorted(event.asset_id for event in seen) == sorted(row.id for row in made)
        assert {event.verb for event in seen} == {"ontology.object.state_changed"}
        assert all(event.payload["to_state"] == "not_contacted" for event in seen)
        # The dispatched instances are the persisted rows.
        persisted = {event.id for row in made for event in _events(db_session, row.id)}
        assert {event.id for event in seen} == persisted

    def test_existing_states_are_left_alone(self, db_session: Session, project: Project) -> None:
        """An object already in the machine keeps its state, history, and events."""
        _type(db_session, project, "outreach_thread", config=CONFIG)
        moved = _entity(db_session, project, "outreach_thread", "Moved")
        fresh = _entity(db_session, project, "outreach_thread", "Fresh")
        record_state_transition(
            db_session,
            object_state=ensure_object_state(db_session, moved),
            entity=moved,
            to_state="contacted",
        )
        db_session.commit()

        assert _ignite(db_session, project, [moved.id, fresh.id]) == 1

        (moved_state,) = _states(db_session, moved.id)
        assert moved_state.state == "contacted"
        assert len(_transitions(db_session, moved.id)) == 2
        assert len(_events(db_session, moved.id)) == 2
        assert _states(db_session, fresh.id)[0].state == "not_contacted"

    def test_rerun_writes_nothing(self, db_session: Session, project: Project) -> None:
        _type(db_session, project, "outreach_thread", config=CONFIG)
        made = [_entity(db_session, project, "outreach_thread", f"Thread {i}") for i in range(3)]
        ids = [row.id for row in made]

        assert _ignite(db_session, project, ids) == 3
        assert _ignite(db_session, project, ids) == 0

        for entity_id in ids:
            assert len(_states(db_session, entity_id)) == 1
            assert len(_transitions(db_session, entity_id)) == 1
            assert len(_events(db_session, entity_id)) == 1

    def test_archived_and_foreign_entities_are_skipped(
        self, db_session: Session, project: Project
    ) -> None:
        _type(db_session, project, "outreach_thread", config=CONFIG)
        archived = _entity(db_session, project, "outreach_thread", "Archived")
        foreign = Entity(
            tenant_id=uuid.uuid4(),
            project_id=project.id,
            entity_type="outreach_thread",
            canonical_name="Foreign tenant",
        )
        db_session.add(foreign)
        db_session.flush()
        archived.archived_at = utcnow()
        db_session.add(archived)
        db_session.commit()

        assert _ignite(db_session, project, [archived.id, foreign.id, uuid.uuid4()]) == 0
        assert _states(db_session, archived.id) == []
        assert _states(db_session, foreign.id) == []


def test_bulk_entry_uses_one_global_lock_order(monkeypatch: pytest.MonkeyPatch) -> None:
    ids = [uuid.UUID(int=4), uuid.UUID(int=1), uuid.UUID(int=3), uuid.UUID(int=2), uuid.UUID(int=1)]
    chunks: list[list[uuid.UUID]] = []

    def record_chunk(*_args, chunk, **_kwargs) -> int:
        chunks.append(list(chunk))
        return len(chunk)

    monkeypatch.setattr(object_state_bulk, "_CHUNK", 2)
    monkeypatch.setattr(object_state_bulk, "_enter_chunk", record_chunk)

    entered = object_state_bulk.enter_initial_states(
        object(),
        entity_ids=ids,
        project_id=uuid.uuid4(),
        initial_state="new",
    )

    assert chunks == [[uuid.UUID(int=1), uuid.UUID(int=2)], [uuid.UUID(int=3), uuid.UUID(int=4)]]
    assert entered == 4


class TestBulkSetByType:
    """The filter form. Naming 500 uuids forced the caller to page a set its
    own writes were shrinking, so OFFSET walked off the end and the work
    looked finished when 103 objects still had no state."""

    def _tool(self, session_factory, project: Project, admin_user, workspace_id):
        from backend.core.agent.ontology_workspace import OntologyWorkspaceControlTool
        from backend.tests.core.agent.workspace_build_tool_test_helpers import auth_user

        return OntologyWorkspaceControlTool(
            session_factory,
            project.id,
            user_id=admin_user.id,
            auth_user=auth_user(admin_user),
            fallback_workspace_id=str(workspace_id),
        )

    @pytest.mark.usefixtures("acting_admin")
    def test_one_call_sets_every_stateless_object_of_a_type(
        self, db_session: Session, session_factory, project: Project, admin_user
    ) -> None:
        import asyncio

        from backend.models.workspaces.ontology import OntologyWorkspace

        workspace = OntologyWorkspace(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="Studio",
            created_by=admin_user.id,
        )
        db_session.add(workspace)
        _type(db_session, project, "outreach_thread", config=CONFIG)
        made = [_entity(db_session, project, "outreach_thread", f"Thread {i}") for i in range(5)]
        db_session.commit()

        tool = self._tool(session_factory, project, admin_user, workspace.id)
        result = asyncio.run(
            tool.execute({"action": "set_object_states", "entity_type": "outreach_thread"})
        )

        assert "error" not in result, result
        assert result["updated"] == 5
        # The number that stops the caller paginating.
        assert result["remaining_unset"] == {"outreach_thread": 0}
        for entity in made:
            assert _states(db_session, entity.id)[0].state == "not_contacted"

    def test_a_type_with_no_initial_state_says_so_instead_of_guessing(
        self, db_session: Session, session_factory, project: Project, admin_user
    ) -> None:
        import asyncio

        from backend.models.workspaces.ontology import OntologyWorkspace

        workspace = OntologyWorkspace(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="Studio",
            created_by=admin_user.id,
        )
        db_session.add(workspace)
        _type(db_session, project, "prospect_candidacy", config={"enabled": True})
        _entity(db_session, project, "prospect_candidacy", "Candidate A")
        db_session.commit()

        tool = self._tool(session_factory, project, admin_user, workspace.id)
        result = asyncio.run(
            tool.execute({"action": "set_object_states", "entity_type": "prospect_candidacy"})
        )

        assert "declares no initial_state" in result["error"]
