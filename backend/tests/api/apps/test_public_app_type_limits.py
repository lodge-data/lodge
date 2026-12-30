"""An open link answers for the entity types its app reads, and no others.

The visitor holds the link and calls the read address directly, with arguments the
app never sends. Someone signed in reads as themselves and is not limited.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.api.public_apps.network import PUBLIC_NETWORK_READS
from backend.api.public_apps.type_limits import TYPE_NOT_RELEASED
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.workspaces.app_publications import PublicAppPublication
from backend.tests.api.apps.test_public_app_source_projects import World
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID

pytestmark = pytest.mark.integration

_READS_JOBS = {
    "src/App.tsx": (
        "import { listEntities } from '@lodge/sdk';\n"
        "export default function App() {\n"
        "  void listEntities({ entityType: 'job' });\n"
        "  return null;\n"
        "}\n"
    )
}


class Board(World):
    """A project of jobs and people whose app shows jobs only."""

    def __init__(self, session: Session, client: TestClient, files: dict[str, str]) -> None:
        super().__init__(session, client)
        self.person = self.entities[self.home.id]
        self.job = self._typed("job", "Head coach")
        self.other_job = self._typed("job", "Assistant coach")
        self.links = {
            "person": self._link(self.job, self.person),
            "job": self._link(self.job, self.other_job),
        }
        saved = client.patch(
            f"/api/app-workspaces/{self.workspace['id']}",
            json={"expected_revision": self.workspace["revision"], "files_upsert": files},
            headers=self.headers,
        )
        assert saved.status_code == 200, saved.text
        self.workspace = saved.json()
        published = self.publish(None)
        assert published.status_code == 200, published.text
        self.publication = published.json()["publication"]
        self.base = f"/api/public-apps/{self.publication['token']}"

    def _typed(self, entity_type: str, name: str) -> Entity:
        entity = self._entity(self.home, name)
        entity.entity_type = entity_type
        self.session.add(entity)
        self.session.commit()
        return entity

    def _link(
        self, start: Entity, end: Entity, relationship_type: str = "related_to"
    ) -> EntityRelationship:
        link = EntityRelationship(
            tenant_id=self.home.tenant_id,
            project_id=self.home.id,
            from_entity_id=start.id,
            to_entity_id=end.id,
            relationship_type=relationship_type,
        )
        self.session.add(link)
        self.session.commit()
        return link

    def get(self, path: str, **params: Any) -> Any:
        return self.client.get(f"{self.base}{path}", params=params, headers={})

    def post(self, path: str, body: dict[str, Any]) -> Any:
        return self.client.post(f"{self.base}{path}", json=body, headers={})


@pytest.fixture(autouse=True)
def _administer_the_apps_tenant(publisher: TestClient) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)


@pytest.fixture
def board(client: TestClient, db_session: Session) -> Board:
    return Board(db_session, client, _READS_JOBS)


def _refused(response: Any) -> None:
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == TYPE_NOT_RELEASED


def _ids(answer: Any) -> set[str]:
    rows = answer["items"] if isinstance(answer, dict) else answer
    return {str(row["id"]) for row in rows}


def test_the_types_are_worked_out_when_the_app_is_published(board: Board) -> None:
    assert board.publication["read_entity_types"] == ["job"]


def test_records_of_the_apps_types_are_answered_and_others_refused(board: Board) -> None:
    for path in ("/ontology/entities", "/ontology/entities/page"):
        shown = board.get(path, entity_type="job")
        assert shown.status_code == 200, shown.text
        assert _ids(shown.json()) == {str(board.job.id), str(board.other_job.id)}
        _refused(board.get(path, entity_type="person"))
        _refused(board.get(path))
    person = str(board.person.id)
    _refused(board.get("/ontology/entities/page", entity_type="job", related_entity_type="person"))
    assert board.get(f"/ontology/entities/{person}").status_code == 404
    assert board.get(f"/ontology/entities/{person}/relationships").status_code == 404
    assert board.get(f"/ontology/entities/{person}/timeseries").status_code == 404
    assert board.get(f"/assets/entity/{person}/avatar").status_code == 404
    assert board.get("/value-history", entity_id=person).status_code == 404
    assert board.get("/value-source", entity_id=person).status_code == 404
    assert (
        board.get("/value-source", relationship_id=str(board.links["person"].id)).status_code == 404
    )


def test_a_batch_leaves_out_other_types_and_says_not_found(board: Board) -> None:
    missing = uuid.uuid4()
    asked = [str(board.person.id), str(board.job.id), str(missing)]
    answer = board.post("/ontology/entities/batch", {"entity_ids": asked})
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert _ids(body) == {str(board.job.id)}
    assert [(ref["requested_id"], ref["status"]) for ref in body["refs"]] == [
        (asked[0], "not_found"),
        (asked[1], "live"),
        (asked[2], "not_found"),
    ]
    assert "Home Person" not in answer.text
    assert board.post("/ontology/entities/batch", {"entity_ids": asked[:1]}).status_code == 404


def test_links_to_other_types_are_left_out_everywhere(board: Board) -> None:
    job = str(board.job.id)
    answers = [
        board.get("/ontology/relationships"),
        # A visitor's entity leaves out fields the signed-in model requires, which the
        # shared client checks every answer against.
        TestClient(board.client.app).get(f"{board.base}/ontology/entities/{job}"),
        board.get(f"/ontology/entities/{job}/relationships"),
        board.get("/ontology/entities/page", entity_type="job", relationship_limit=5),
        board.post("/ontology/entities/relationships/batch", {"entity_ids": [job]}),
        board.post(
            "/ontology/relationships/traverse",
            {"start_entity_ids": [job], "relationship_types": ["related_to"], "max_depth": 2},
        ),
    ]
    for answer in answers:
        assert answer.status_code == 200, answer.text
        assert str(board.links["job"].id) in answer.text, answer.url
        assert str(board.links["person"].id) not in answer.text, answer.url
        assert "Home Person" not in answer.text, answer.url


def test_a_breakdown_groups_only_by_the_apps_types(board: Board) -> None:
    jobs = [board._typed("job", f"Job {number}") for number in range(4)]
    people = [board._typed("person", f"Hidden Person {number}") for number in range(2)]
    parents = [board._typed("job", f"Parent {number}") for number in range(2)]
    for number, job in enumerate(jobs):
        board._link(job, people[number % 2], "held_by")
        board._link(job, parents[number % 2], "reports_to")
    refs = [{"entity_id": str(job.id)} for job in jobs]
    answer = board.post("/value-breakdown", {"refs": refs})
    assert answer.status_code == 200, answer.text
    assert {
        group["label"]
        for dimension in answer.json()["dimensions"]
        if dimension["kind"] == "related"
        for group in dimension["groups"]
    } == {"Parent 0", "Parent 1"}
    drilled = board.post(
        "/value-breakdown",
        {"refs": refs, "path": [{"dimension": "rel:held_by", "key": str(people[0].id)}]},
    )
    assert drilled.status_code == 200, drilled.text
    assert drilled.json()["records"]["items"] == []
    for shown in (answer, drilled):
        assert "Hidden Person" not in shown.text
        assert "held_by" not in shown.text


def test_a_repeat_read_is_limited_too(board: Board) -> None:
    first = board.get("/ontology/entities/page", entity_type="job", relationship_limit=5)
    again = board.client.get(
        f"{board.base}/ontology/entities/page",
        params={"entity_type": "job", "relationship_limit": 5},
        headers={"Accept-Encoding": "gzip"},
    )
    assert again.json() == first.json()
    unchanged = board.client.get(
        f"{board.base}/ontology/entities/page",
        params={"entity_type": "job", "relationship_limit": 5},
        headers={"If-None-Match": first.headers["etag"]},
    )
    assert unchanged.status_code == 304


def test_search_finds_only_the_apps_types(board: Board) -> None:
    found = board.get("/network/search", q="coach")
    assert found.status_code == 200, found.text
    assert str(board.job.id) in found.text
    hidden = board.get("/network/search", q="Home Person")
    assert hidden.status_code == 200, hidden.text
    assert str(board.person.id) not in hidden.text
    _refused(board.get("/network/search", q="Home", entity_type="person"))


def test_reads_that_cannot_be_limited_are_refused(board: Board) -> None:
    _refused(board.get("/ontology/entities/facets"))
    _refused(board.get("/ontology/entities/property-values", key="email"))
    _refused(board.get("/network/graph"))
    _refused(board.get(f"/network/entity/{board.job.id}"))
    _refused(board.get("/realtime/operational-map/events"))


def test_only_reviewed_network_reads_are_open_to_a_limited_link() -> None:
    allowed = {read.operation_id for read in PUBLIC_NETWORK_READS if read.types is not None}
    assert {name for name in allowed if "basemap" not in name} == {
        "public_app_network_search",
        "public_app_entity_timeseries_snapshot",
    }


def test_an_app_that_cannot_be_limited_still_answers_and_warns(
    client: TestClient, db_session: Session
) -> None:
    board = Board(
        db_session,
        client,
        {
            "src/App.tsx": (
                "import { listEntities } from '@lodge/sdk';\n"
                "export default function App() { void listEntities({}); return null; }\n"
            )
        },
    )
    assert board.publication["read_entity_types"] is None
    assert board.get("/ontology/entities", entity_type="person").status_code == 200


def test_a_publication_from_before_limits_answers_as_it_did(board: Board) -> None:
    row = board.session.exec(
        select(PublicAppPublication).where(
            PublicAppPublication.id == uuid.UUID(board.publication["id"])
        )
    ).one()
    row.read_entity_types = None
    board.session.add(row)
    board.session.commit()
    assert board.get("/ontology/entities", entity_type="person").status_code == 200
