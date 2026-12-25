"""Body-id reads select by the resolved id: a merged-away id reads as its survivor (G1)."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlmodel import Session

from backend.api.ontology.entity_ref_reads import resolve_selected_ids
from backend.models.projects.projects import Project
from backend.tests.api.ontology.test_entity_ref_reads import _delete_row
from backend.tests.support.merged_entities import make_entities, merge_into

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

_WINDOW = {"start": "2026-01-01T00:00:00Z", "end": "2026-01-02T00:00:00Z"}


def test_resolve_selected_ids_follows_merges_once_for_the_whole_list(
    db_session: Session, project: Project
) -> None:
    survivor, merged, gone, live = make_entities(db_session, project, 4)
    merge_into(db_session, project, survivor, merged)
    db_session.commit()
    survivor_id, merged_id, gone_id, live_id = survivor.id, merged.id, gone.id, live.id
    unknown = uuid.uuid4()
    ids = [merged_id, gone_id, live_id, survivor_id, unknown]
    _delete_row(db_session, gone_id)
    statements: list[str] = []

    def record(_conn, _cursor, statement, *_args):
        statements.append(statement)

    engine = db_session.get_bind().engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        resolved = resolve_selected_ids(
            db_session, project_id=project.id, tenant_id=project.tenant_id, entity_ids=ids
        )
    finally:
        event.remove(engine, "before_cursor_execute", record)

    # The merged id becomes its survivor (deduplicated against the survivor's own
    # id); deleted and unknown ids stay and match no row.
    assert resolved == [survivor_id, gone_id, live_id, unknown]
    # A fixed number of statements, whatever the number of ids.
    assert len(statements) < 15


def test_geo_tracks_read_a_merged_id_as_its_survivor(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    survivor, merged = make_entities(db_session, project, 2)
    merge_into(db_session, project, survivor, merged)
    db_session.commit()

    response = admin_client.post(
        "/api/network/geo/tracks",
        json={"project_id": str(project.id), "entity_ids": [str(merged.id)], **_WINDOW},
    )

    assert response.status_code == 200, response.text
    assert response.json()["entity_ids"] == [str(survivor.id)]


def test_state_history_reads_a_merged_id_as_its_survivor(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    survivor, merged = make_entities(db_session, project, 2)
    merge_into(db_session, project, survivor, merged)
    db_session.commit()

    response = admin_client.post(
        "/api/network/geo/object-state-history",
        json={"project_id": str(project.id), "entity_ids": [str(merged.id)], **_WINDOW},
    )

    assert response.status_code == 200, response.text
    assert response.json()["entity_ids"] == [str(survivor.id)]


def test_object_states_select_by_the_survivor(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    survivor, merged, gone = make_entities(db_session, project, 3)
    merge_into(db_session, project, survivor, merged)
    db_session.commit()
    merged_id, gone_id = merged.id, gone.id
    _delete_row(db_session, gone_id)

    response = admin_client.post(
        "/api/network/geo/object-states",
        json={"project_id": str(project.id), "entity_ids": [str(merged_id), str(gone_id)]},
    )

    assert response.status_code == 200, response.text
    # The survivor is the one visible entity asked about; the deleted id selects nothing.
    assert response.json()["stateless_count"] == 1


def test_traverse_starts_from_the_survivor_of_a_merged_id(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    survivor, merged = make_entities(db_session, project, 2)
    merge_into(db_session, project, survivor, merged)
    db_session.commit()

    response = admin_client.post(
        "/api/ontology/relationships/traverse",
        params={"project_id": str(project.id)},
        json={"start_entity_ids": [str(merged.id)], "relationship_types": ["knows"]},
    )

    assert response.status_code == 200, response.text
    assert response.json()["start_entity_ids"] == [str(survivor.id)]


def test_a_related_cohort_selects_through_the_survivor_of_a_merged_id(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    from backend.models.knowledge.entities import EntityRelationship

    survivor, merged, other = make_entities(db_session, project, 3)
    merge_into(db_session, project, survivor, merged)
    db_session.add(
        EntityRelationship(
            project_id=project.id,
            tenant_id=project.tenant_id,
            from_entity_id=other.id,
            to_entity_id=survivor.id,
            relationship_type="knows",
            confidence=0.9,
            review_status="accepted",
        )
    )
    db_session.commit()
    other_id = str(other.id)

    response = admin_client.post(
        "/api/ontology/entities/page",
        params={"project_id": str(project.id), "relationship_type": "knows", "view": "summary"},
        json={"entity_ids": [str(merged.id)]},
    )

    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()["items"]] == [other_id]
