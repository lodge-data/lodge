"""Document page text and quote verification routes: contract and access."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

import backend.core.auth.tokens as tokens
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.tests.support.document_citation_fixtures import (
    PAGE_2_BODY,
    PAGE_2_TITLE,
    make_paged_document,
)

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _patch_async_redis(async_redis):
    return async_redis


def _bearer(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens.issue_token_pair(user).access_token}"}


def test_page_route_returns_the_page_text_and_element_offsets(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    paged = make_paged_document(db_session, project)

    response = admin_client.get(f"/api/documents/{paged.id}/pages/2")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["page_number"] == 2
    assert body["text"] == f"{PAGE_2_TITLE}\n\n{PAGE_2_BODY}"
    assert body["char_count"] == len(body["text"])
    assert [
        (e["element_id"], body["text"][e["start_offset"] : e["end_offset"]])
        for e in body["elements"]
    ] == [("p2-e0", PAGE_2_TITLE), ("p2-e1", PAGE_2_BODY)]


def test_page_route_missing_page_and_invalid_number(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    paged = make_paged_document(db_session, project)

    assert admin_client.get(f"/api/documents/{paged.id}/pages/9").status_code == 404
    assert admin_client.get(f"/api/documents/{paged.id}/pages/0").status_code == 422


def test_verify_quote_route_reports_verified_and_mismatch(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    paged = make_paged_document(db_session, project)

    verified = admin_client.post(
        f"/api/documents/{paged.id}/verify-quote",
        json={"quote": "works at  Acme Corp", "page_number": 2},
    )
    wrong_page = admin_client.post(
        f"/api/documents/{paged.id}/verify-quote",
        json={"quote": "Beacon LLC hired Jane Roe", "page_number": 1},
    )
    by_chunk = admin_client.post(
        f"/api/documents/{paged.id}/verify-quote",
        json={"quote": "general counsel", "chunk_index": 1},
    )

    assert verified.status_code == 200, verified.text
    assert verified.json()["status"] == "verified"
    assert verified.json()["match"]["element_id"] == "p2-e1"
    assert wrong_page.status_code == 200
    assert wrong_page.json()["status"] == "mismatch"
    assert wrong_page.json()["found_on_pages"] == [3]
    assert by_chunk.json()["status"] == "verified"
    assert by_chunk.json()["chunk_id"] == str(paged.chunks[1].id)


@pytest.mark.parametrize(
    "body",
    [
        {"quote": "Acme"},
        {"quote": "Acme", "page_number": 1, "chunk_index": 0},
        {"quote": "", "page_number": 1},
        {"quote": "x" * 4001, "page_number": 1},
        {"quote": "Acme", "page_number": 0},
    ],
)
def test_verify_quote_route_refuses_malformed_citations(
    admin_client: TestClient, db_session: Session, project: Project, body: dict
) -> None:
    paged = make_paged_document(db_session, project)

    response = admin_client.post(f"/api/documents/{paged.id}/verify-quote", json=body)

    assert response.status_code == 422


def test_project_scope_refuses_a_document_from_another_project(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    paged = make_paged_document(db_session, project)
    other = uuid.uuid4()

    page = admin_client.get(f"/api/documents/{paged.id}/pages/1?project_id={other}")
    quote = admin_client.post(
        f"/api/documents/{paged.id}/verify-quote?project_id={other}",
        json={"quote": "Acme Corp", "page_number": 1},
    )
    scoped = admin_client.get(f"/api/documents/{paged.id}/pages/1?project_id={project.id}")

    assert page.status_code == 404
    assert quote.status_code == 404
    assert scoped.status_code == 200


def test_outsider_is_denied_both_routes(
    user_client: TestClient, db_session: Session, project: Project
) -> None:
    paged = make_paged_document(db_session, project)

    page = user_client.get(f"/api/documents/{paged.id}/pages/1")
    quote = user_client.post(
        f"/api/documents/{paged.id}/verify-quote",
        json={"quote": "Acme Corp", "page_number": 1},
    )

    assert page.status_code == 404
    assert quote.status_code == 404


def test_cross_tenant_caller_gets_not_found(
    client: TestClient, db_session: Session, admin_user: User
) -> None:
    from backend.core.auth.local import hash_password

    tenants = []
    for slug in ("cite-a", "cite-b"):
        tenant = Tenant(id=uuid.uuid4(), name=slug, slug=slug, status="active")
        db_session.add(tenant)
        tenants.append(tenant)
    db_session.commit()
    owner = User(
        id=uuid.uuid4(),
        email="owner@cite-a.test",
        display_name="owner",
        hashed_password=hash_password("testpass"),
        is_active=True,
        auth_provider="local",
        tenant_id=tenants[0].id,
    )
    intruder = User(
        id=uuid.uuid4(),
        email="intruder@cite-b.test",
        display_name="intruder",
        hashed_password=hash_password("testpass"),
        is_active=True,
        auth_provider="local",
        tenant_id=tenants[1].id,
    )
    db_session.add(owner)
    db_session.add(intruder)
    db_session.commit()
    project_a = Project(
        id=uuid.uuid4(), name="A", description="", owner_id=owner.id, tenant_id=tenants[0].id
    )
    db_session.add(project_a)
    db_session.commit()
    paged = make_paged_document(db_session, project_a)

    owner_read = client.get(f"/api/documents/{paged.id}/pages/1", headers=_bearer(owner))
    page = client.get(f"/api/documents/{paged.id}/pages/1", headers=_bearer(intruder))
    quote = client.post(
        f"/api/documents/{paged.id}/verify-quote",
        json={"quote": "Acme Corp", "page_number": 1},
        headers=_bearer(intruder),
    )

    assert owner_read.status_code == 200, owner_read.text
    assert page.status_code == 404
    assert quote.status_code == 404


def test_metadata_only_member_is_denied_both_content_routes(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    from backend.core.auth.local import hash_password

    paged = make_paged_document(db_session, project)
    reviewer = User(
        id=uuid.uuid4(),
        email="metadata-only@test.local",
        display_name="metadata-only",
        hashed_password=hash_password("testpass"),
        is_active=True,
        auth_provider="local",
        tenant_id=project.tenant_id,
    )
    db_session.add(reviewer)
    db_session.commit()
    role = admin_client.post(
        "/api/admin/roles",
        headers={"X-Tenant-ID": str(project.tenant_id)},
        json={
            "key": "metadata_reader",
            "name": "Metadata reader",
            "scope": "project",
            "project_id": str(project.id),
            "capabilities": ["project.read", "asset.read.metadata"],
        },
    )
    assert role.status_code in (200, 201), role.text
    member = admin_client.post(
        f"/api/projects/{project.id}/members",
        json={"user_id": str(reviewer.id), "role_id": role.json()["id"]},
    )
    assert member.status_code == 201, member.text

    headers = _bearer(reviewer)
    metadata = admin_client.get(f"/api/documents/{paged.id}", headers=headers)
    page = admin_client.get(f"/api/documents/{paged.id}/pages/1", headers=headers)
    quote = admin_client.post(
        f"/api/documents/{paged.id}/verify-quote",
        json={"quote": "Acme Corp", "page_number": 1},
        headers=headers,
    )

    assert metadata.status_code == 200, metadata.text
    assert page.status_code == 404
    assert quote.status_code == 404


def test_soft_deleted_document_is_not_found(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    from datetime import UTC, datetime

    paged = make_paged_document(db_session, project)
    paged.document.deleted_at = datetime.now(UTC)
    db_session.add(paged.document)
    db_session.commit()

    page = admin_client.get(f"/api/documents/{paged.id}/pages/1")
    quote = admin_client.post(
        f"/api/documents/{paged.id}/verify-quote",
        json={"quote": "Acme Corp", "page_number": 1},
    )

    assert page.status_code == 404
    assert quote.status_code == 404


def test_app_originated_document_upload_is_deferred_to_the_worker(
    admin_client: TestClient, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    import backend.api.documents.upload as upload

    calls: list[str] = []

    class _Pipeline:
        async def process_file(self, **kwargs):
            calls.append("inline")
            raise AssertionError("an app upload must not be processed inline")

    monkeypatch.setattr(upload, "_get_pipeline", lambda: _Pipeline())

    def defer(pipeline, *, filename: str, **kwargs):
        calls.append("deferred")
        return {
            "filename": filename,
            "status": "pending",
            "asset_kind": "document",
            "document_id": uuid.uuid4(),
            "file_id": None,
            "chunk_count": 0,
            "error": None,
            "job_id": uuid.uuid4(),
        }

    monkeypatch.setattr(upload, "_defer_document_processing", defer)

    response = admin_client.post(
        "/api/documents/upload",
        data={"project_id": str(project.id)},
        files={"file": ("notes.txt", b"small text document", "text/plain")},
        headers={"X-Lodge-App-Workspace-Id": "app"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "pending"
    assert calls == ["deferred"]
