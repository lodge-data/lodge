"""A published app shows its viewers the documents its publisher releases, and no others.

A visitor of a published app reads records with no content access. The
publisher releases chosen documents of the app's projects; the visitor then
reads, for those documents only, the cited quotes behind entity values
(``/ontology/entities/{id}/document-citations``) and their page text. The
original file is never served to a visitor. A release is decided again on
every read: withdrawing it, deleting the document, or the publisher losing
content access ends it at once. A document outside the app's projects, or
one the publisher cannot read, cannot be released.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.tests.api.apps.test_external_app_source_projects import _ANONYMOUS
from backend.tests.api.apps.test_public_app_source_projects import World, world
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID
from backend.tests.support.document_citation_fixtures import (
    PAGE_1,
    PagedDocument,
    make_paged_document,
)
from backend.tests.support.guest_access import define_dimension, restrict_operation

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

__all__ = ["world"]

HQ_QUOTE = "Acme Corp is headquartered in Springfield"
COUNSEL_QUOTE = "Jane Roe works at Acme Corp as general counsel"
_REFUSED = (
    "An evidence document must be a document you can read in this app's project "
    "or in a source project it reads."
)


@pytest.fixture(autouse=True)
def _administer_the_apps_tenant(publisher: TestClient) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)


class Evidence:
    """``world.home`` with an organization whose two values cite two documents."""

    def __init__(self, world: World) -> None:
        self.world = world
        session = world.session
        session.add(
            EntityTypeDefinition(
                tenant_id=world.home.tenant_id,
                project_id=world.home.id,
                name="person",
                display_name="Person",
                properties=[
                    {"name": "headquarters", "type": "string", "temporal": False},
                    {"name": "counsel", "type": "string", "temporal": False},
                ],
            )
        )
        session.commit()
        self.entity = world.entities[world.home.id]
        self.released = make_paged_document(session, world.home)
        self.withheld = make_paged_document(session, world.home)
        self.foreign = make_paged_document(session, world.other)
        session.commit()
        self._cite("headquarters", "Springfield", self.released, 1, HQ_QUOTE)
        self._cite("counsel", "Jane Roe", self.withheld, 2, COUNSEL_QUOTE)

    def _cite(self, name: str, value: str, paged: PagedDocument, page: int, quote: str) -> None:
        response = self.world.client.post(
            f"/api/ontology/entities/{self.entity.id}/properties/{name}/document-evidence",
            json={
                "value": value,
                "document_id": str(paged.id),
                "page_number": page,
                "quote": quote,
            },
            headers=self.world.headers,
        )
        assert response.status_code == 201, response.text

    @property
    def evidence_url(self) -> str:
        return f"{self.world.publication_url}/evidence-documents"

    def release(self, *documents: PagedDocument | uuid.UUID) -> Any:
        ids = [str(d.id if isinstance(d, PagedDocument) else d) for d in documents]
        return self.world.client.put(
            self.evidence_url, json={"evidence_document_ids": ids}, headers=self.world.headers
        )


@pytest.fixture
def evidence(world: World) -> Evidence:
    return Evidence(world)


def _published(evidence: Evidence) -> str:
    published = evidence.world.publish(None)
    assert published.status_code == 200, published.text
    return published.json()["publication"]["token"]


def _citations(visitor: TestClient, token: str, evidence: Evidence) -> dict[str, Any]:
    response = visitor.get(
        f"/api/public-apps/{token}/ontology/entities/{evidence.entity.id}/document-citations"
    )
    assert response.status_code == 200, response.text
    return response.json()


def _page(visitor: TestClient, token: str, paged: PagedDocument, page: int = 1) -> Any:
    return visitor.get(f"/api/public-apps/{token}/documents/{paged.id}/pages/{page}")


def test_a_visitor_reads_no_document_until_the_publisher_releases_it(
    evidence: Evidence, visitor: TestClient
) -> None:
    token = _published(evidence)
    before = _citations(visitor, token, evidence)
    assert before["properties"] == {} and before["withheld_count"] == 2
    assert _page(visitor, token, evidence.released).status_code == 404

    released = evidence.release(evidence.released)
    assert released.status_code == 200, released.text
    assert released.json()["publication"]["evidence_documents"] == [
        {"document_id": str(evidence.released.id), "title": "Board minutes", "released": True}
    ]

    after = _citations(visitor, token, evidence)
    assert after["withheld_count"] == 1 and after["complete"] is True
    assert list(after["properties"]) == ["headquarters"]
    [citation] = after["properties"]["headquarters"]
    assert citation["document_id"] == str(evidence.released.id)
    assert citation["document_title"] == "Board minutes"
    assert citation["page_number"] == 1
    assert citation["quote"] == HQ_QUOTE
    assert citation["verification"]["status"] == "verified"

    page = _page(visitor, token, evidence.released)
    assert page.status_code == 200, page.text
    assert PAGE_1 in page.json()["text"]
    # The document left unreleased stays exactly as missing as one that does not exist.
    hidden = _page(visitor, token, evidence.withheld, 2)
    missing = visitor.get(f"/api/public-apps/{token}/documents/{uuid.uuid4()}/pages/1")
    assert hidden.status_code == missing.status_code == 404
    assert hidden.json() == missing.json()


def test_a_visitor_never_gets_the_original_file(evidence: Evidence, visitor: TestClient) -> None:
    token = _published(evidence)
    assert evidence.release(evidence.released).status_code == 200
    response = visitor.get(f"/api/public-apps/{token}/documents/{evidence.released.id}/original")
    assert response.status_code in {404, 405}


def test_withdrawing_or_deleting_a_document_ends_its_release_on_the_next_read(
    evidence: Evidence, visitor: TestClient
) -> None:
    token = _published(evidence)
    assert evidence.release(evidence.released, evidence.withheld).status_code == 200
    assert set(_citations(visitor, token, evidence)["properties"]) == {"headquarters", "counsel"}

    assert evidence.release(evidence.released).status_code == 200
    assert set(_citations(visitor, token, evidence)["properties"]) == {"headquarters"}
    assert _page(visitor, token, evidence.withheld, 2).status_code == 404

    evidence.world.session.execute(
        text("UPDATE documents SET deleted_at = now() WHERE id = :id"),
        {"id": evidence.released.id},
    )
    evidence.world.session.commit()
    gone = _citations(visitor, token, evidence)
    assert gone["properties"] == {}
    assert _page(visitor, token, evidence.released).status_code == 404


def test_a_release_ends_when_the_publisher_who_made_it_can_no_longer_read_it(
    evidence: Evidence, visitor: TestClient
) -> None:
    token = _published(evidence)
    assert evidence.release(evidence.released).status_code == 200
    # Re-attribute the release to someone who never read the app's project.
    evidence.world.session.execute(
        text("UPDATE publication_evidence_documents SET added_by = :u"),
        {"u": evidence.world.owner.id},
    )
    evidence.world.session.commit()
    assert _citations(visitor, token, evidence)["properties"] == {}
    assert _page(visitor, token, evidence.released).status_code == 404
    [state] = evidence.world.state()["evidence_documents"]
    assert state["released"] is False


def test_only_a_readable_document_of_the_apps_projects_can_be_released(
    evidence: Evidence,
) -> None:
    _published(evidence)
    outside = evidence.release(evidence.foreign)
    unknown = evidence.release(uuid.uuid4())
    assert outside.status_code == unknown.status_code == 422
    assert outside.json() == unknown.json() == {"detail": _REFUSED}
    assert evidence.world.state()["evidence_documents"] == []


def test_evidence_documents_need_a_live_publication(evidence: Evidence) -> None:
    assert evidence.release(evidence.released).status_code == 404


def test_publishing_releases_documents_in_the_same_request(
    evidence: Evidence, visitor: TestClient
) -> None:
    world = evidence.world
    body = {
        "revision": world.workspace["revision"],
        "javascript": 'export default function App() { return "public"; }\n',
        "css": "",
        "theme": {"mode": "light", "tone": "neutral", "tokens": {"--background": "oklch(1 0 0)"}},
        "evidence_document_ids": [str(evidence.released.id)],
    }
    published = world.client.post(world.publication_url, json=body, headers=world.headers)
    assert published.status_code == 200, published.text
    token = published.json()["publication"]["token"]
    assert set(_citations(visitor, token, evidence)["properties"]) == {"headquarters"}


def test_a_signed_in_member_reads_every_citation_they_may_read(evidence: Evidence) -> None:
    response = evidence.world.client.get(
        f"/api/ontology/entities/{evidence.entity.id}/document-citations",
        headers=evidence.world.headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body["properties"]) == {"headquarters", "counsel"}
    assert body["withheld_count"] == 0
    assert body["properties"]["counsel"][0]["page_number"] == 2


def test_an_external_app_releases_documents_at_registration_and_update(
    evidence: Evidence, visitor: TestClient
) -> None:
    world = evidence.world
    registered = world.client.post(
        f"/api/projects/{world.home.id}/external-apps",
        json={
            "name": "Evidence site",
            "allowed_origins": ["https://evidence.example.com"],
            "access": _ANONYMOUS,
            "evidence_document_ids": [str(evidence.released.id)],
        },
        headers=world.headers,
    )
    assert registered.status_code == 201, registered.text
    app = registered.json()
    assert [d["document_id"] for d in app["evidence_documents"]] == [str(evidence.released.id)]
    assert set(_citations(visitor, app["app_id"], evidence)["properties"]) == {"headquarters"}

    updated = world.client.patch(
        f"/api/projects/{world.home.id}/external-apps/{app['id']}",
        json={"evidence_document_ids": [str(evidence.withheld.id)]},
        headers=world.headers,
    )
    assert updated.status_code == 200, updated.text
    assert set(_citations(visitor, app["app_id"], evidence)["properties"]) == {"counsel"}


def _keep_out_of_apps(evidence: Evidence, paged: PagedDocument) -> None:
    """Mark ``paged`` as not shown in published apps (its ``embed`` requirement)."""

    session = evidence.world.session
    defined = define_dimension(session, evidence.world.home, "clearance", ["analyst"])
    restrict_operation(session, defined, "document", paged.id, "embed", "analyst")
    session.commit()


def test_a_document_kept_out_of_published_apps_cannot_be_released(
    evidence: Evidence, visitor: TestClient
) -> None:
    token = _published(evidence)
    _keep_out_of_apps(evidence, evidence.released)

    refused = evidence.release(evidence.released)

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == (
        "A document marked as not shown in published apps cannot be released."
    )
    assert _citations(visitor, token, evidence)["properties"] == {}


def test_marking_a_released_document_out_of_apps_ends_its_release(
    evidence: Evidence, visitor: TestClient
) -> None:
    token = _published(evidence)
    assert evidence.release(evidence.released).status_code == 200
    assert list(_citations(visitor, token, evidence)["properties"]) == ["headquarters"]

    _keep_out_of_apps(evidence, evidence.released)

    after = _citations(visitor, token, evidence)
    assert after["properties"] == {} and after["withheld_count"] == 2
    assert _page(visitor, token, evidence.released).status_code == 404
    state = evidence.world.client.get(
        evidence.world.publication_url, headers=evidence.world.headers
    )
    [document] = state.json()["publication"]["evidence_documents"]
    assert document["released"] is False


def test_only_the_citations_of_current_values_are_read(
    evidence: Evidence, visitor: TestClient
) -> None:
    token = _published(evidence)
    assert evidence.release(evidence.released, evidence.withheld).status_code == 200
    session = evidence.world.session
    session.execute(
        text(
            "UPDATE ontology_property_provenance SET status = 'superseded' "
            "WHERE entity_id = :entity AND property_name = 'counsel'"
        ),
        {"entity": evidence.entity.id},
    )
    session.commit()

    read = _citations(visitor, token, evidence)

    assert list(read["properties"]) == ["headquarters"]
    assert read["withheld_count"] == 0
    assert "status" not in read["properties"]["headquarters"][0]


def test_a_malformed_document_id_is_refused_before_any_read(
    evidence: Evidence, visitor: TestClient
) -> None:
    token = _published(evidence)

    response = visitor.get(f"/api/public-apps/{token}/documents/not-a-document/pages/1")

    assert response.status_code == 422
