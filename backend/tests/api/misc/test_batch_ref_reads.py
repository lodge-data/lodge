"""The relationship and time-series snapshot batches resolve every requested id (G1)."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.tests.api.ontology.test_entity_ref_reads import _delete_row
from backend.tests.support.merged_entities import make_entities, merge_into

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

_ROUTES = {
    "relationships": ("/api/ontology/entities/relationships/batch", {}),
    "snapshot": (
        "/api/ontology/entities/timeseries-snapshot/batch",
        {"as_of": "2026-01-01T00:00:00Z"},
    ),
}


def _post(client: TestClient, route: str, project: Project, ids: list[uuid.UUID]):
    path, extra = _ROUTES[route]
    response = client.post(
        path,
        params={"project_id": str(project.id)},
        json={"entity_ids": [str(i) for i in ids], **extra},
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("route", sorted(_ROUTES))
def test_merged_deleted_and_unknown_ids_each_get_a_ref(
    admin_client: TestClient, db_session: Session, project: Project, route: str
) -> None:
    survivor, merged, gone, live = make_entities(db_session, project, 4)
    merge_into(db_session, project, survivor, merged)
    db_session.commit()
    survivor_id, merged_id, gone_id, live_id = survivor.id, merged.id, gone.id, live.id
    _delete_row(db_session, gone_id, survivor_id)
    unknown = uuid.uuid4()

    body = _post(admin_client, route, project, [merged_id, gone_id, live_id, unknown])

    refs = {ref["requested_id"]: ref for ref in body["refs"]}
    assert [ref["requested_id"] for ref in body["refs"]] == [
        str(i) for i in (merged_id, gone_id, live_id, unknown)
    ]
    assert refs[str(merged_id)]["status"] == "redirect"
    assert refs[str(merged_id)]["entity_id"] == str(survivor_id)
    assert refs[str(gone_id)]["status"] == "tombstone"
    assert refs[str(gone_id)]["reason"] == "branch_purged"
    assert refs[str(live_id)]["status"] == "live"
    assert refs[str(unknown)]["status"] == "not_found"
    # The survivor answers for the merged id, and the deleted and unknown ids are omitted.
    assert {item["entity_id"] for item in body["items"]} == {str(survivor_id), str(live_id)}


def test_a_request_without_ids_is_unchanged(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    make_entities(db_session, project, 1)
    db_session.commit()
    response = admin_client.post(
        _ROUTES["snapshot"][0],
        params={"project_id": str(project.id)},
        json={"cohort": {"entity_type": "organization"}, **_ROUTES["snapshot"][1]},
    )
    assert "refs" not in response.json()
