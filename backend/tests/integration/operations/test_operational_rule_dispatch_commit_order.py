"""A rule-waking event committed by a long transaction still fires, once.

Real connections, real commits: the property under test is what a concurrent
sweep can see while another transaction is still writing, which one test
transaction cannot express.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.operational_rules import (
    OperationalRule,
    OperationalRuleFiring,
)
from backend.models.projects.projects import Project
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.ontology.operations import create_operation_type
from backend.modules.ontology.rules.dispatch import dispatch_events_for_project as dispatch
from backend.tests.support.acting_person import acting_as
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.support.pipeline_actors import as_pipeline_worker

pytestmark = pytest.mark.integration

# The scheduled sweep runs as a system worker.
dispatch_events_for_project = as_pipeline_worker(dispatch)


@pytest.fixture
def committed_rule(engine):
    owner_id = uuid.uuid4()
    with acting_as(owner_id, DEFAULT_TEST_TENANT_ID), Session(engine) as session:
        owner = User(
            id=owner_id,
            email=f"rule-order-{owner_id}@test.local",
            display_name="Planner",
            tenant_id=DEFAULT_TEST_TENANT_ID,
        )
        session.add(owner)
        session.flush()
        project = Project(
            name="Rule commit order", owner_id=owner.id, tenant_id=DEFAULT_TEST_TENANT_ID
        )
        session.add(project)
        session.flush()
        session.add(
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="schedule",
                display_name="Schedule",
                stratum=STRATUM_OPERATIONAL,
                operational_config={
                    "enabled": True,
                    "initial_state": "proposed",
                    "states": [
                        {"name": "proposed", "display_name": "Proposed"},
                        {"name": "issued", "display_name": "Issued"},
                    ],
                },
            )
        )
        entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="schedule",
            canonical_name="Schedule rev 1",
        )
        session.add(entity)
        operation_type = create_operation_type(
            session,
            project=project,
            name="decide_schedule",
            display_name="Decide schedule",
            target_entity_type="schedule",
            approval_policy={"requires_approval": True, "required_role": "editor"},
            execution_adapter="noop",
            actor_id=owner.id,
        )
        session.add(
            OperationalRule(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="New schedule needs a decision",
                entity_type="schedule",
                trigger_kind="state_entered",
                trigger_config={"state": "proposed"},
                operation_type_id=operation_type.id,
                enabled=True,
                created_by=owner.id,
            )
        )
        session.commit()
        ids = (project.id, project.tenant_id, entity.id, owner.id)
    try:
        yield ids
    finally:
        with Session(engine) as session:
            session.execute(text("DELETE FROM domain_events WHERE project_id=:id"), {"id": ids[0]})
            session.execute(text("DELETE FROM projects WHERE id=:id"), {"id": ids[0]})
            session.execute(text("DELETE FROM users WHERE id=:id"), {"id": ids[3]})
            session.commit()


def test_an_event_committed_after_a_sweep_behind_its_stamp_fires_once(
    engine, committed_rule
) -> None:
    project_id, tenant_id, entity_id, owner_id = committed_rule
    with Session(engine) as sweeper:
        dispatch_events_for_project(sweeper, project_id=project_id)
        sweeper.commit()

    # A materialization stamps its state event, then keeps writing for a long
    # time before it commits.
    writer = Session(engine)
    try:
        with acting_as(owner_id, tenant_id):
            event = publish_and_persist(
                writer,
                build_domain_event(
                    verb="ontology.object.state_changed",
                    asset_kind="entity",
                    asset_id=entity_id,
                    project_id=project_id,
                    tenant_id=tenant_id,
                    emitted_at=datetime.now(timezone.utc) - timedelta(hours=1),
                    payload={"to_state": "proposed", "from_state": None},
                ),
            )
            event_id = event.id

        # Sweeps commit meanwhile. They cannot see the event, and must not
        # move the watermark past it.
        with Session(engine) as sweeper:
            during = dispatch_events_for_project(sweeper, project_id=project_id)
            sweeper.commit()
        assert during["fired"] == 0

        writer.commit()
    finally:
        writer.close()

    with Session(engine) as sweeper:
        after = dispatch_events_for_project(sweeper, project_id=project_id)
        sweeper.commit()
    with acting_as(owner_id, tenant_id), Session(engine) as sweeper:
        again = dispatch_events_for_project(sweeper, project_id=project_id)
        sweeper.commit()
        firings = sweeper.exec(
            select(OperationalRuleFiring).where(
                OperationalRuleFiring.project_id == project_id,
                OperationalRuleFiring.status == "succeeded",
            )
        ).all()

    assert after["fired"] == 1
    assert again["fired"] == 0
    assert [firing.entity_id for firing in firings] == [entity_id]
    assert str(event_id) in firings[0].occurrence_key
