"""API coverage for document extractions held for review."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, func, select

from backend.api.admin_ontology import extraction_reviews
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.knowledge.ontology_extraction_reviews import OntologyExtractionReview
from backend.models.projects.projects import Project
from backend.modules.ontology.extraction_review.hold import hold_document_extraction
from backend.tests.support.document_citation_fixtures import PagedDocument, make_paged_document
from backend.tests.support.ontology_extraction_contracts import configure_document_extraction
from backend.tests.unit.ontology.test_single_pass_page_citations import (
    JANE_CONTEXT,
    _extraction,
    _seed_ontology,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

BASE = "/api/admin/ontology/extraction-reviews"


@pytest.fixture(autouse=True)
def _no_embeddings_or_broker(monkeypatch: pytest.MonkeyPatch) -> list[uuid.UUID]:
    """Type binding without an embedding service; resolution enqueues captured."""

    monkeypatch.setattr(
        "backend.modules.ontology.vocabulary_resolution.project_type_embedding_context",
        lambda session, *, tenant_id, project_id: None,
    )
    enqueued: list[uuid.UUID] = []
    monkeypatch.setattr(
        "backend.api.admin_ontology.extraction_reviews.enqueue_entity_resolution_run",
        lambda *, run_id: enqueued.append(run_id),
    )
    return enqueued


def _held(db_session: Session, project: Project) -> tuple[PagedDocument, OntologyExtractionReview]:
    paged = make_paged_document(db_session, project)
    review = hold_document_extraction(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        document_id=paged.id,
        extraction=_extraction(paged.id),
        projection_run_id=None,
        allowed_entity_types=(),
        allowed_relationship_types=(),
        project_relationships=True,
    )
    db_session.commit()
    return paged, review


def _entity_names(db_session: Session, project: Project) -> set[str]:
    db_session.expire_all()
    return set(
        db_session.exec(select(Entity.canonical_name).where(col(Entity.project_id) == project.id))
    )


def test_routes_conceal_inaccessible_projects(user_client: TestClient) -> None:
    unknown = str(uuid.uuid4())

    assert user_client.get(BASE, params={"project_id": unknown}).status_code == 404
    assert user_client.get(f"{BASE}/settings", params={"project_id": unknown}).status_code == 404
    assert user_client.get(f"{BASE}/{unknown}").status_code == 404


def test_decisions_and_settings_require_tenant_ontology_manage(
    user_client: TestClient, db_session: Session, project: Project
) -> None:
    _, review = _held(db_session, project)

    responses = [
        user_client.post(f"{BASE}/{review.id}/accept", json={}),
        user_client.post(f"{BASE}/{review.id}/reject", json={}),
        user_client.post(
            f"{BASE}/bulk",
            json={"project_id": str(project.id), "ids": [str(review.id)], "decision": "reject"},
        ),
        user_client.put(f"{BASE}/settings", json={"project_id": str(project.id), "mode": "hold"}),
    ]

    assert [response.status_code for response in responses] == [403, 403, 403, 403]
    db_session.refresh(review)
    assert review.status == "pending"


def test_settings_round_trip(admin_client: TestClient, project: Project) -> None:
    params = {"project_id": str(project.id)}
    assert admin_client.get(f"{BASE}/settings", params=params).json()["mode"] == "off"

    updated = admin_client.put(
        f"{BASE}/settings", json={"project_id": str(project.id), "mode": "hold"}
    )
    invalid = admin_client.put(
        f"{BASE}/settings", json={"project_id": str(project.id), "mode": "sometimes"}
    )

    assert updated.status_code == 200
    assert admin_client.get(f"{BASE}/settings", params=params).json()["mode"] == "hold"
    assert invalid.status_code == 422


def test_list_and_detail_read_the_held_extraction(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    paged, review = _held(db_session, project)

    listing = admin_client.get(BASE, params={"project_id": str(project.id), "status": "pending"})
    detail = admin_client.get(f"{BASE}/{review.id}")

    assert listing.status_code == 200
    body = listing.json()
    assert body["total"] == 1
    [row] = body["items"]
    assert row["document_name"] == paged.document.title
    assert (row["records_count"], row["relations_count"]) == (3, 1)
    assert "extraction" not in row
    assert detail.status_code == 200
    payload = detail.json()
    groups = {group["entity_type"]: group["items"] for group in payload["entity_groups"]}
    assert [item["name"] for item in groups["person"]] == ["Jane Roe"]
    assert groups["person"][0]["evidence"] == [
        {"quote": JANE_CONTEXT, "page_number": 2, "located": True}
    ]
    [relation] = payload["relations"]
    assert (relation["subject"]["name"], relation["predicate"], relation["object"]["name"]) == (
        "Jane Roe",
        "employed_by",
        "Acme Corp",
    )


def test_accept_with_exclusions_writes_the_rest_and_409s_on_repeat(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed_ontology(db_session, project)
    _, review = _held(db_session, project)

    accepted = admin_client.post(
        f"{BASE}/{review.id}/accept", json={"exclude": ["e2"], "note": "not in scope"}
    )
    again = admin_client.post(f"{BASE}/{review.id}/accept", json={})
    reject_after = admin_client.post(f"{BASE}/{review.id}/reject", json={})

    assert accepted.status_code == 200, accepted.text
    body = accepted.json()
    assert body["status"] == "partially_accepted"
    assert body["outcome"]["entities_created"] == 2
    assert body["outcome"]["relationships_created"] == 1
    assert _entity_names(db_session, project) == {"Acme Corp", "Jane Roe"}
    assert again.status_code == 409
    assert reject_after.status_code == 409


def test_accept_rejects_unknown_item_keys(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _, review = _held(db_session, project)

    response = admin_client.post(f"{BASE}/{review.id}/accept", json={"exclude": ["e9"]})

    assert response.status_code == 422
    db_session.refresh(review)
    assert review.status == "pending"


def test_reject_writes_nothing(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed_ontology(db_session, project)
    _, review = _held(db_session, project)

    response = admin_client.post(f"{BASE}/{review.id}/reject", json={"note": "duplicate"})

    assert response.status_code == 200
    assert response.json()["status"] == "rejected"
    assert response.json()["decision_note"] == "duplicate"
    assert _entity_names(db_session, project) == set()


def test_bulk_decides_each_review_and_reports_failures(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed_ontology(db_session, project)
    _, first = _held(db_session, project)
    _, second = _held(db_session, project)
    _, decided = _held(db_session, project)
    admin_client.post(f"{BASE}/{decided.id}/reject", json={})

    response = admin_client.post(
        f"{BASE}/bulk",
        json={
            "project_id": str(project.id),
            "ids": [str(first.id), str(second.id), str(decided.id), str(uuid.uuid4())],
            "decision": "accept",
        },
    )

    assert response.status_code == 200, response.text
    results = response.json()["results"]
    assert [result.get("status") for result in results[:2]] == ["accepted", "accepted"]
    assert "already rejected" in results[2]["error"]
    assert results[3]["error"] == "extraction review not found"
    db_session.expire_all()
    statuses = {
        row.id: row.status
        for row in db_session.exec(
            select(OntologyExtractionReview).where(
                col(OntologyExtractionReview.project_id) == project.id
            )
        )
    }
    assert statuses == {first.id: "accepted", second.id: "accepted", decided.id: "rejected"}


def test_bulk_failure_keeps_the_exception_text_out_of_the_response(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_ontology(db_session, project)
    _, review = _held(db_session, project)

    def fail(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("INSERT INTO entities VALUES ('private name')")

    monkeypatch.setattr(extraction_reviews, "_decide", fail)
    response = admin_client.post(
        f"{BASE}/bulk",
        json={"project_id": str(project.id), "ids": [str(review.id)], "decision": "accept"},
    )

    assert response.status_code == 200, response.text
    (result,) = response.json()["results"]
    assert result["error"].startswith("accept failed.")
    assert "private name" not in response.text and "INSERT" not in response.text


def test_bulk_reject_and_curation_count(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _, first = _held(db_session, project)
    _, second = _held(db_session, project)
    counts = admin_client.get(
        "/api/admin/ontology/curation-counts", params={"project_id": str(project.id)}
    )
    assert counts.json()["extractions_pending"] == 2

    response = admin_client.post(
        f"{BASE}/bulk",
        json={
            "project_id": str(project.id),
            "ids": [str(first.id), str(second.id)],
            "decision": "reject",
        },
    )

    assert [result["status"] for result in response.json()["results"]] == [
        "rejected",
        "rejected",
    ]
    counts = admin_client.get(
        "/api/admin/ontology/curation-counts", params={"project_id": str(project.id)}
    )
    assert counts.json()["extractions_pending"] == 0


def test_accept_queues_resolution_for_written_types(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    install_fake_adjudicator,
    _no_embeddings_or_broker: list[uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent", lambda session: True
    )
    install_fake_adjudicator()
    _seed_ontology(db_session, project)
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        version=1,
        enabled=True,
        strategy="probabilistic_auto",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        activation_gate_config={
            "enabled": True,
            "source_definition_required": False,
            "fail_on_candidate_truncation": True,
        },
    )
    db_session.add(contract)
    db_session.commit()
    extracted, first = _held(db_session, project)
    configure_document_extraction(db_session, extracted.document)
    extracted, second = _held(db_session, project)
    configure_document_extraction(db_session, extracted.document)
    db_session.commit()

    one = admin_client.post(f"{BASE}/{first.id}/accept", json={})
    two = admin_client.post(f"{BASE}/{second.id}/accept", json={})

    assert one.status_code == 200, one.text
    [run_id] = one.json()["outcome"]["resolution"]["queued_run_ids"]
    assert _no_embeddings_or_broker == [uuid.UUID(run_id)]
    # The queued run is still active, so the second acceptance reuses it.
    assert two.json()["outcome"]["resolution"]["already_active_contract_ids"] == [str(contract.id)]
    runs = db_session.exec(
        select(func.count())
        .select_from(EntityResolutionRun)
        .where(col(EntityResolutionRun.project_id) == project.id)
    ).one()
    assert runs == 1
