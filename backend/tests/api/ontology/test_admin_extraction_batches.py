"""Admin extraction-batch job-control API tests."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.tests.support.ontology_extraction_contracts import configure_document_extraction

pytestmark = pytest.mark.integration

_BASE = "/api/admin/ontology/extraction-batches"


@pytest.fixture(autouse=True)
def stub_enqueue(monkeypatch: pytest.MonkeyPatch) -> list[uuid.UUID]:
    """Record enqueue calls instead of dispatching to the (absent) broker."""
    calls: list[uuid.UUID] = []

    def _record(*, batch_id: uuid.UUID) -> None:
        calls.append(batch_id)

    import backend.api.admin_ontology.extraction_batches.routes as routes

    monkeypatch.setattr(routes, "enqueue_extraction_batch", _record)
    return calls


def _doc(session: Session, project: Project) -> Document:
    document = Document(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="api-doc",
        source_path=f"/docs/{uuid.uuid4().hex}.txt",
        mime_type="text/plain",
        kind="text",
        processing_status="complete",
        chunk_count=2,
    )
    session.add(document)
    configure_document_extraction(session, document)
    session.commit()
    return document


def test_create_lists_gets_and_lifecycle(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    stub_enqueue: list[uuid.UUID],
) -> None:
    doc_a = _doc(db_session, project)
    doc_b = _doc(db_session, project)

    create = admin_client.post(
        _BASE,
        json={
            "project_id": str(project.id),
            "scope_kind": "selected",
            "document_ids": [str(doc_a.id), str(doc_b.id)],
            "config": {"concurrency": 2, "chunk_size_tokens": 5000},
        },
    )
    assert create.status_code == 202, create.text
    body = create.json()
    batch_id = body["id"]
    assert body["status"] == "queued"
    assert body["scope_kind"] == "selected"
    assert body["config"]["concurrency"] == 2
    assert body["config"]["chunk_size_tokens"] == 5000
    assert body["progress"] == 0.0
    assert body["eta_seconds"] is None
    assert stub_enqueue == [uuid.UUID(batch_id)]

    listed = admin_client.get(_BASE, params={"project_id": str(project.id)})
    assert listed.status_code == 200, listed.text
    assert [row["id"] for row in listed.json()] == [batch_id]

    got = admin_client.get(f"{_BASE}/{batch_id}")
    assert got.status_code == 200
    assert got.json()["id"] == batch_id

    paused = admin_client.post(f"{_BASE}/{batch_id}/pause")
    assert paused.status_code == 200
    assert paused.json()["status"] == "paused"

    resumed = admin_client.post(f"{_BASE}/{batch_id}/resume")
    assert resumed.status_code == 200
    assert resumed.json()["status"] == "queued"
    assert stub_enqueue == [uuid.UUID(batch_id), uuid.UUID(batch_id)]

    cancelled = admin_client.post(f"{_BASE}/{batch_id}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"


def test_scope_preview_counts(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    doc_a = _doc(db_session, project)
    _doc(db_session, project)

    all_preview = admin_client.get(
        f"{_BASE}/scope-preview",
        params={"project_id": str(project.id), "scope_kind": "all"},
    )
    assert all_preview.status_code == 200, all_preview.text
    assert all_preview.json()["count"] == 2

    selected_preview = admin_client.get(
        f"{_BASE}/scope-preview",
        params={
            "project_id": str(project.id),
            "scope_kind": "selected",
            "document_ids": [str(doc_a.id)],
        },
    )
    assert selected_preview.status_code == 200
    assert selected_preview.json()["count"] == 1


def test_create_rejects_unknown_scope_kind(admin_client: TestClient, project: Project) -> None:
    response = admin_client.post(
        _BASE,
        json={"project_id": str(project.id), "scope_kind": "bogus"},
    )
    assert response.status_code == 400


def test_create_selected_requires_document_ids(admin_client: TestClient, project: Project) -> None:
    response = admin_client.post(
        _BASE,
        json={"project_id": str(project.id), "scope_kind": "selected", "document_ids": []},
    )
    assert response.status_code == 400


def test_cancel_completed_batch_conflicts(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    from backend.models.knowledge.ontology_extraction_batches import OntologyExtractionBatch

    batch = OntologyExtractionBatch(
        project_id=project.id,
        tenant_id=project.tenant_id,
        scope_kind="all",
        status="completed",
    )
    db_session.add(batch)
    db_session.commit()

    response = admin_client.post(f"{_BASE}/{batch.id}/cancel")
    assert response.status_code == 409


def test_resume_non_paused_conflicts(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    from backend.models.knowledge.ontology_extraction_batches import OntologyExtractionBatch

    batch = OntologyExtractionBatch(
        project_id=project.id,
        tenant_id=project.tenant_id,
        scope_kind="all",
        status="queued",
    )
    db_session.add(batch)
    db_session.commit()

    response = admin_client.post(f"{_BASE}/{batch.id}/resume")
    assert response.status_code == 409


def test_get_missing_batch_404(admin_client: TestClient) -> None:
    response = admin_client.get(f"{_BASE}/{uuid.uuid4()}")
    assert response.status_code == 404


def test_create_rejects_second_active_batch_per_project(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    stub_enqueue: list[uuid.UUID],
) -> None:
    _doc(db_session, project)
    first = admin_client.post(
        _BASE,
        json={"project_id": str(project.id), "scope_kind": "all"},
    )
    assert first.status_code == 202, first.text

    # A second create while the first is non-terminal (queued) is a 409.
    second = admin_client.post(
        _BASE,
        json={"project_id": str(project.id), "scope_kind": "never_run"},
    )
    assert second.status_code == 409, second.text

    # Cancelling the first (terminal) frees the project for a new batch.
    cancelled = admin_client.post(f"{_BASE}/{first.json()['id']}/cancel")
    assert cancelled.status_code == 200
    third = admin_client.post(
        _BASE,
        json={"project_id": str(project.id), "scope_kind": "all"},
    )
    assert third.status_code == 202, third.text


def test_update_config_merges_live_knobs(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    stub_enqueue: list[uuid.UUID],
) -> None:
    _doc(db_session, project)
    create = admin_client.post(
        _BASE,
        json={
            "project_id": str(project.id),
            "scope_kind": "all",
            "config": {
                "concurrency": 2,
                "chunk_size_tokens": 5000,
                "rate_limit_stop": 5,
                "project_relationships": False,
            },
        },
    )
    assert create.status_code == 202, create.text
    batch_id = create.json()["id"]

    patched = admin_client.patch(f"{_BASE}/{batch_id}/config", json={"concurrency": 8})
    assert patched.status_code == 200, patched.text
    config = patched.json()["config"]
    assert config["concurrency"] == 8
    # Untouched keys survive the merge.
    assert config["chunk_size_tokens"] == 5000
    assert config["rate_limit_stop"] == 5
    assert config["project_relationships"] is False

    both = admin_client.patch(
        f"{_BASE}/{batch_id}/config",
        json={"concurrency": 3, "rate_limit_stop": 10},
    )
    assert both.status_code == 200, both.text
    assert both.json()["config"]["concurrency"] == 3
    assert both.json()["config"]["rate_limit_stop"] == 10

    # A config edit never re-enqueues the runner: a live runner re-reads the
    # row each wave, and a queued/paused batch picks the change up on claim.
    assert stub_enqueue == [uuid.UUID(batch_id)]

    # Editable while paused too (the change applies on resume).
    paused = admin_client.post(f"{_BASE}/{batch_id}/pause")
    assert paused.status_code == 200
    while_paused = admin_client.patch(f"{_BASE}/{batch_id}/config", json={"concurrency": 1})
    assert while_paused.status_code == 200, while_paused.text
    assert while_paused.json()["config"]["concurrency"] == 1


@pytest.mark.parametrize(
    "payload",
    [
        {"concurrency": 0},
        {"concurrency": 13},
        {"rate_limit_stop": -1},
        {"rate_limit_stop": 1001},
    ],
)
def test_update_config_rejects_out_of_range(
    admin_client: TestClient, db_session: Session, project: Project, payload: dict
) -> None:
    _doc(db_session, project)
    create = admin_client.post(
        _BASE,
        json={"project_id": str(project.id), "scope_kind": "all"},
    )
    assert create.status_code == 202, create.text

    response = admin_client.patch(f"{_BASE}/{create.json()['id']}/config", json=payload)
    assert response.status_code == 422, response.text


def test_update_config_terminal_batch_conflicts(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    from backend.models.knowledge.ontology_extraction_batches import OntologyExtractionBatch

    batch = OntologyExtractionBatch(
        project_id=project.id,
        tenant_id=project.tenant_id,
        scope_kind="all",
        status="completed",
    )
    db_session.add(batch)
    db_session.commit()

    response = admin_client.patch(f"{_BASE}/{batch.id}/config", json={"concurrency": 2})
    assert response.status_code == 409


def test_update_config_missing_batch_404(admin_client: TestClient) -> None:
    response = admin_client.patch(f"{_BASE}/{uuid.uuid4()}/config", json={"concurrency": 2})
    assert response.status_code == 404


def test_create_rejects_below_floor_chunk_size(admin_client: TestClient, project: Project) -> None:
    response = admin_client.post(
        _BASE,
        json={
            "project_id": str(project.id),
            "scope_kind": "all",
            "config": {"chunk_size_tokens": 1},
        },
    )
    # Chunk-size floor of 1000 (cost-DoS guard) rejects a 1-token window.
    assert response.status_code == 422, response.text


def test_create_rejects_over_cap_concurrency(admin_client: TestClient, project: Project) -> None:
    response = admin_client.post(
        _BASE,
        json={
            "project_id": str(project.id),
            "scope_kind": "all",
            "config": {"concurrency": 999},
        },
    )
    # Concurrency is capped to the pool budget.
    assert response.status_code == 422, response.text


@pytest.fixture(autouse=True)
def extraction_agent_available(monkeypatch):
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent", lambda session: True
    )


def test_missing_contract_creates_no_batch_and_enqueues_nothing(
    admin_client, db_session, project, stub_enqueue
):
    doc = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Unconfigured source",
        source_path="/fixture/unconfigured.txt",
        processing_status="complete",
        kind="text",
        chunk_count=1,
    )
    db_session.add(doc)
    db_session.commit()
    for scope in ["all", "selected"]:
        response = admin_client.post(
            _BASE,
            json={
                "project_id": str(project.id),
                "scope_kind": scope,
                "document_ids": [str(doc.id)],
            },
        )
        assert response.status_code == 400, response.text
        assert "configured, ready extraction contract" in response.json()["detail"]
    assert stub_enqueue == []
    assert admin_client.get(_BASE, params={"project_id": str(project.id)}).json() == []
