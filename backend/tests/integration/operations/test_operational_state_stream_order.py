"""Live intake and an action on the same record never wait on each other's stream.

The stream is locked only while a transaction commits, so an event emitted early
in a long intake holds nothing another writer needs.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.ontology.operations.object_state import ensure_object_state
from backend.tests.integration.operations.test_operational_rule_dispatch_commit_order import (
    committed_rule,  # noqa: F401, F811
)
from backend.tests.support.acting_person import acting_as

pytestmark = pytest.mark.integration


def test_action_commits_while_intake_has_emitted_on_the_same_stream(
    engine,
    owner_engine,
    committed_rule,  # noqa: F811
):
    project_id, tenant_id, entity_id, actor_id = committed_rule

    def action():
        with acting_as(actor_id, tenant_id), Session(engine) as session:
            session.execute(text("SET LOCAL lock_timeout = '4s'"))
            entity = session.get(Entity, entity_id)
            # Entering the initial state emits on the stream intake wrote to.
            ensure_object_state(session, entity, actor_kind="operation", actor_id=actor_id)
            session.commit()

    # Intake has emitted a track event and is about to update the same object's
    # lifecycle. The action must neither wait for it nor keep the object from it.
    with (
        acting_as(actor_id, tenant_id),
        Session(engine) as intake,
        ThreadPoolExecutor(max_workers=1) as executor,
    ):
        publish_and_persist(
            intake,
            build_domain_event(
                verb="ontology.track.observations_appended",
                asset_kind="entity",
                asset_id=entity_id,
                project_id=project_id,
                tenant_id=tenant_id,
                payload={"observation_count": 1},
            ),
        )
        try:
            executor.submit(action).result(timeout=5)
            intake.execute(
                text("SELECT id FROM entities WHERE id=:id FOR UPDATE NOWAIT"),
                {"id": entity_id},
            ).scalar_one()
            intake.commit()
        finally:
            intake.rollback()

    with Session(owner_engine) as inspector:
        verbs = inspector.execute(
            text(
                "SELECT e.verb FROM operational_map_events m "
                "JOIN domain_events e ON e.id = m.domain_event_id "
                "WHERE m.project_id=:id ORDER BY m.sequence"
            ),
            {"id": project_id},
        ).scalars()
        # Readers follow the stream by sequence, so it is the commit order.
        assert list(verbs) == [
            "ontology.object.state_changed",
            "ontology.track.observations_appended",
        ]
