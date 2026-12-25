"""A person's save never waits for a background refresh of the same project.

A source refresh and an access recalculation hold the project access lock (1963)
for their whole transaction. A save used to take the same lock, so it queued
behind them, and it deadlocked when they met in the opposite order. A save now
shares the project's rules (1966), which a rule change takes only while it
commits, and the requirement (1964) of each record it writes or links to.
"""

from __future__ import annotations

import os
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import OperationalError
from sqlmodel import Session

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.db.lock_contention import LockContended, is_lock_contention
from backend.core.middleware.principal_context import principal_scope, request_principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.events.bus import build_domain_event
from backend.modules.ontology.active_revision_access import ensure_active_entity_graph_revision
from backend.modules.ontology.entity_profiles.current_edit import (
    current_principal_user,
    write_current_profile_patch,
)
from backend.modules.ontology.identity_resolution.revisions.revision_helpers import (
    lock_entity_graph_revision_project,
)
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.object_state_bulk import enter_initial_states
from backend.modules.permissions.data_access import work
from backend.modules.permissions.data_access.authority import Actor
from backend.modules.permissions.data_access.governance_records import process_records
from backend.modules.permissions.data_access.grant_inputs import lock_grant_input_writes
from backend.modules.permissions.data_access.principal_work import enqueue_principal_refresh
from backend.modules.permissions.data_access.rule_store import create_rule, delete_rule, list_rules
from backend.modules.permissions.data_access.rules import (
    ClassificationRule,
    GrantRule,
    GrantScope,
    PrincipalSelector,
    RecordIdentity,
    RelatedValues,
    RelationshipStep,
)
from backend.modules.realtime.operational_map_outbox import enqueue_operational_map_event
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.workers import access_context

pytestmark = pytest.mark.integration


@dataclass
class Roster:
    """An athlete, their manager's rule, and the action that logs a touchpoint."""

    f: AccessFixture
    owner_engine: Engine
    engine: Engine
    athlete: uuid.UUID
    staff: uuid.UUID
    log_touchpoint: uuid.UUID

    @property
    def person(self) -> uuid.UUID:
        return uuid.UUID(self.f.principal.principal_id)

    @contextmanager
    def request(self, *, wait_ms: int = 1500) -> Iterator[Session]:
        """A signed-in person's request, which fails if any lock takes too long."""
        with (
            request_principal_scope(),
            tenant_scope(self.f.tenant),
            principal_scope(self.f.principal),
            Session(self.engine) as session,
        ):
            session.execute(
                text("SELECT set_config('lock_timeout',:wait,false)"), {"wait": f"{wait_ms}ms"}
            )
            session.commit()
            yield session

    def record_touchpoint(self, session: Session) -> None:
        capabilities = BUILTIN_ROLE_CAPABILITIES["admin"]
        run = create_operation_run(
            session,
            operation_type=session.get(OntologyOperationTypeDefinition, self.log_touchpoint),
            target_entity=session.get(Entity, self.athlete),
            actor_id=self.person,
            caller_capabilities=capabilities,
        )
        execute_operation_run(
            session, run=run, actor_id=self.person, caller_capabilities=capabilities
        )
        assert run.status == "succeeded", run.result


@pytest.fixture
def roster(access_fixture, owner_engine, engine) -> Iterator[Roster]:
    f = access_fixture
    actor = Actor(uuid.UUID(f.principal.principal_id), administrator=True)
    with Session(owner_engine) as session:
        session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id,project_id,dimension_id,"
                "holder_kind,holder_id,may_grant,may_assign,may_remove) "
                "VALUES (:t,:p,:d,'user',:u,true,true,true)"
            ),
            {"t": f.tenant, "p": f.project, "d": f.dimension, "u": f.principal.principal_id},
        )
        for name in ("athlete", "staff", "touchpoint"):
            session.add(
                EntityTypeDefinition(
                    tenant_id=f.tenant,
                    project_id=f.project,
                    name=name,
                    display_name=name.title(),
                    stratum=STRATUM_OPERATIONAL,
                    operational_config={
                        "enabled": True,
                        "initial_state": "active",
                        "states": [{"name": "active", "display_name": "Active"}],
                    },
                )
            )
        for name, start in (("touchpoint_with", "touchpoint"), ("manages", "staff")):
            session.add(
                RelationshipTypeDefinition(
                    tenant_id=f.tenant,
                    project_id=f.project,
                    name=name,
                    display_name=name,
                    from_entity_type=start,
                    to_entity_type="athlete",
                    cardinality="many_to_many",
                    properties=[],
                )
            )
        session.flush()
        athlete, staff = (
            Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type=kind,
                canonical_name=name,
                properties={},
            )
            for kind, name in (("athlete", "Test Athlete"), ("staff", "Test Manager"))
        )
        session.add_all([athlete, staff])
        session.flush()
        create_rule(
            session,
            f.project,
            actor,
            name="Managers see their athletes",
            rule=GrantRule(
                selector=PrincipalSelector(source="linked_entity"),
                scopes=(
                    GrantScope(
                        dimension_id=f.dimension,
                        values=RelatedValues(
                            path=(
                                RelationshipStep(relationship_type="manages", direction="outgoing"),
                            ),
                            value=RecordIdentity(),
                        ),
                    ),
                ),
            ),
        )
        create_rule(
            session,
            f.project,
            actor,
            name="Athletes and their touchpoints",
            rule=ClassificationRule.model_validate(
                {
                    "selector": {"asset_kinds": ["entity"], "entity_types": []},
                    "scopes": [
                        {
                            "dimension_id": str(f.dimension),
                            "values": {"source": "constant", "values": ["first"]},
                        }
                    ],
                }
            ),
        )
        operation = create_operation_type(
            session,
            project=session.get(Project, f.project),
            name="log_touchpoint",
            display_name="Log touchpoint",
            target_entity_type="athlete",
            approval_policy={"requires_approval": False, "allow_auto_execute": True},
            execution_adapter="noop",
            effect_schema={
                "version": 1,
                "effects": [
                    {
                        "kind": "create_entity",
                        "ref": "touchpoint",
                        "entity_type": "touchpoint",
                        "canonical_name": {"value": "Called"},
                        "properties": {},
                    },
                    {
                        "kind": "create_relationship",
                        "relationship_type": "touchpoint_with",
                        "from_ref": "created:touchpoint",
                        "to_ref": "target",
                    },
                ],
            },
            actor_id=actor.user_id,
        )
        session.commit()
        made = Roster(f, owner_engine, engine, athlete.id, staff.id, operation.id)
    yield made
    # The shared fixture removes the project's records, which runs refer to.
    with owner_engine.begin() as connection:
        connection.execute(
            text("DELETE FROM ontology_operation_runs WHERE project_id=:p"), {"p": f.project}
        )


@contextmanager
def background_refresh(roster: Roster) -> Iterator[Connection]:
    """A source refresh in progress: it holds the project until it commits."""
    with roster.owner_engine.connect() as connection, connection.begin():
        with Session(connection, join_transaction_mode="rollback_only") as holder:
            lock_grant_input_writes(holder, roster.f.project)
            holder.commit()
        yield connection


def _announce(session: Session, roster: Roster, verb: str) -> uuid.UUID:
    event = build_domain_event(
        actor_id=None,
        verb=verb,
        asset_kind="entity",
        asset_id=roster.athlete,
        project_id=roster.f.project,
        tenant_id=roster.f.tenant,
        payload={},
    )
    session.add(event)
    session.flush()
    enqueue_operational_map_event(session, event)
    return event.id


def _queued_refreshes(engine: Engine, project: uuid.UUID) -> list[uuid.UUID]:
    with engine.connect() as connection:
        return list(
            connection.execute(
                text(
                    "SELECT id FROM access_work WHERE project_id=:p AND kind='principal' "
                    "AND status='queued'"
                ),
                {"p": project},
            ).scalars()
        )


def _clear_queue(engine: Engine, project: uuid.UUID) -> None:
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM access_work WHERE project_id=:p"), {"p": project})


def _manage(session: Session, roster: Roster) -> None:
    session.add(
        EntityRelationship(
            project_id=roster.f.project,
            tenant_id=roster.f.tenant,
            from_entity_id=roster.staff,
            to_entity_id=roster.athlete,
            relationship_type="manages",
        )
    )
    session.flush()


def test_logging_a_touchpoint_finishes_while_a_refresh_holds_the_project(roster):
    with background_refresh(roster):
        started = time.monotonic()
        with roster.request() as session:
            roster.record_touchpoint(session)
            session.commit()
        assert time.monotonic() - started < 1.5


def test_a_touchpoint_finishes_while_a_refresh_links_to_the_same_athlete(roster):
    with background_refresh(roster) as refresh:
        refresh.execute(
            text("SELECT id FROM entities WHERE id=:id FOR KEY SHARE"), {"id": roster.athlete}
        )
        with Session(refresh, join_transaction_mode="create_savepoint") as writer:
            _announce(writer, roster, "ontology.tabular.materialized")
            with roster.request() as session:
                roster.record_touchpoint(session)
                session.commit()


def test_editing_a_field_finishes_while_a_refresh_holds_the_project(roster):
    with background_refresh(roster) as refresh, roster.request() as session:
        refresh.execute(
            text("SELECT id FROM entities WHERE id=:id FOR KEY SHARE"), {"id": roster.athlete}
        )
        write_current_profile_patch(
            session,
            session.get(Entity, roster.athlete),
            current_principal_user(session),
            {
                "properties": {"note": "Called back"},
                "updated_by": str(roster.person),
                "updated_at": utcnow().isoformat(),
            },
            actor_id=roster.person,
        )
        session.commit()
    with Session(roster.owner_engine) as session:
        assert session.get(Entity, roster.athlete).properties["note"] == "Called back"


def test_assigning_a_manager_does_not_wait_for_a_refresh_that_queued_the_same_grants(roster):
    _clear_queue(roster.owner_engine, roster.f.project)
    with background_refresh(roster) as refresh:
        with Session(refresh, join_transaction_mode="create_savepoint") as writer:
            enqueue_principal_refresh(writer, roster.f.project)
            writer.flush()
            with roster.request() as session:
                _manage(session, roster)
                enqueue_principal_refresh(session, roster.f.project)
                session.commit()
    assert _queued_refreshes(roster.owner_engine, roster.f.project)


def test_a_grant_refresh_queued_by_an_open_save_survives_an_earlier_one_finishing(roster):
    project = roster.f.project
    _clear_queue(roster.owner_engine, project)
    with Session(roster.owner_engine) as earlier:
        enqueue_principal_refresh(earlier, project)
        earlier.commit()
    with Session(roster.owner_engine) as save:
        enqueue_principal_refresh(save, project)
        with Session(roster.owner_engine) as worker:
            (leased,) = work._lease(worker, _queued_refreshes(roster.owner_engine, project))
            work.finish(worker, leased)
            worker.commit()
        save.commit()
    assert len(_queued_refreshes(roster.owner_engine, project)) == 1


def test_leasing_one_grant_refresh_drops_the_committed_duplicates(roster):
    project = roster.f.project
    _clear_queue(roster.owner_engine, project)
    for _ in range(3):
        with Session(roster.owner_engine) as session:
            enqueue_principal_refresh(session, project)
            enqueue_principal_refresh(session, project)
            session.commit()
    queued = _queued_refreshes(roster.owner_engine, project)
    assert len(queued) == 3
    with Session(roster.owner_engine) as worker:
        assert len(work._lease(worker, queued[:1])) == 1
        worker.commit()
    assert _queued_refreshes(roster.owner_engine, project) == []


def test_a_rule_change_commits_only_after_a_save_that_checked_the_old_rules(roster):
    rename = text("UPDATE access_rules SET version=version+1 WHERE project_id=:p")
    with roster.request() as session:
        roster.record_touchpoint(session)
        with pytest.raises(OperationalError) as refused:
            with roster.owner_engine.begin() as change:
                change.execute(text("SET LOCAL lock_timeout='300ms'"))
                change.execute(rename, {"p": roster.f.project})
        assert is_lock_contention(refused.value)
        session.commit()
    with roster.owner_engine.begin() as change:
        change.execute(text("SET LOCAL lock_timeout='300ms'"))
        change.execute(rename, {"p": roster.f.project})


def test_live_events_are_numbered_in_the_order_they_commit(roster):
    with Session(roster.owner_engine) as slow, Session(roster.owner_engine) as quick:
        first_written = _announce(slow, roster, "ontology.tabular.materialized")
        quick.execute(text("SET LOCAL lock_timeout='300ms'"))
        first_committed = _announce(quick, roster, "ontology.object.state_changed")
        quick.commit()
        slow.commit()
    with roster.owner_engine.connect() as connection:
        numbered = dict(
            connection.execute(
                text(
                    "SELECT domain_event_id, sequence FROM operational_map_events "
                    "WHERE domain_event_id IN (:a,:b)"
                ),
                {"a": first_written, "b": first_committed},
            ).all()
        )
    assert numbered[first_committed] < numbered[first_written]


def test_a_save_does_not_wait_for_a_graph_revision_being_compiled(roster):
    with Session(roster.owner_engine) as session:
        project = session.get(Project, roster.f.project)
        ensure_active_entity_graph_revision(session, project)
        session.commit()
        lock_entity_graph_revision_project(
            session, tenant_id=roster.f.tenant, project_id=roster.f.project
        )
        with roster.request() as save:
            ensure_active_entity_graph_revision(save, save.get(Project, roster.f.project))
            roster.record_touchpoint(save)
            save.commit()


def test_a_refresh_leaves_records_that_already_have_a_state_unlocked(roster, monkeypatch):
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    enter = {
        "project_id": roster.f.project,
        "initial_state": "active",
        "tenant_id": roster.f.tenant,
    }
    with Session(roster.owner_engine) as session:
        with access_context.scheduler_access_scope():
            assert enter_initial_states(session, entity_ids=[roster.athlete], **enter) == 1
        session.commit()
    with Session(roster.owner_engine) as refresh:
        with access_context.scheduler_access_scope():
            assert enter_initial_states(refresh, entity_ids=[roster.athlete], **enter) == 0
        with roster.request() as session:
            roster.record_touchpoint(session)
            session.commit()


def _recalculate_athlete(roster: Roster) -> None:
    """What the access worker runs when the athlete changed."""
    with Session(roster.owner_engine) as worker:
        item = SimpleNamespace(target_id=str(roster.athlete), payload={"expand": False})
        process_records(worker, roster.f.project, AssetKind.ENTITY, [item])
        worker.commit()


def test_a_recalculation_gives_way_to_a_link_no_rule_reads(roster):
    with roster.owner_engine.begin() as connection:
        connection.execute(
            text("DELETE FROM access_rules WHERE project_id=:p AND kind='grant'"),
            {"p": roster.f.project},
        )
    with roster.request() as session:
        _manage(session, roster)
        with pytest.raises((LockContended, OperationalError)) as refused:
            _recalculate_athlete(roster)
        assert is_lock_contention(refused.value)
        session.commit()
    _recalculate_athlete(roster)


def test_a_save_finishes_while_a_rule_is_being_applied(roster):
    with background_refresh(roster) as worker:
        worker.execute(
            text("SELECT id FROM access_rules WHERE project_id=:p FOR NO KEY UPDATE NOWAIT"),
            {"p": roster.f.project},
        )
        with roster.request() as session:
            roster.record_touchpoint(session)
            _manage(session, roster)
            session.commit()


def test_deleting_a_rule_waits_for_an_open_save_before_locking_the_rule(roster):
    actor = Actor(roster.person, administrator=True)
    with roster.request() as session:
        roster.record_touchpoint(session)
        with Session(roster.owner_engine) as change:
            rule = list_rules(change, roster.f.project)[0]
            change.execute(text("SET LOCAL lock_timeout='300ms'"))
            with pytest.raises(OperationalError) as refused:
                delete_rule(change, roster.f.project, actor, rule.id)
            assert is_lock_contention(refused.value)
        _manage(session, roster)
        session.commit()
