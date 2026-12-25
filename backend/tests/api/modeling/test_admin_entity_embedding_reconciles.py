"""Admin API for project entity-embedding reconciles.

The ANN candidate lane a probabilistic resolution run depends on reads
``entity_embeddings``, and keeping those current used to be reachable only from
a CLI script. These tests drive the queue/report/cancel surface that makes it
reachable from the product, including the tenant scoping that must hide another
tenant's job behind a 404.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.knowledge.entity_embedding_reconcile import (
    EMBEDDING_RECONCILE_CANCELLED,
    EMBEDDING_RECONCILE_QUEUED,
    EMBEDDING_RECONCILE_RUNNING,
    EMBEDDING_RECONCILE_SUCCEEDED,
    EntityEmbeddingReconcileRun,
)
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration

_BASE = "/api/admin/entity-embedding-reconciles"


@pytest.fixture(autouse=True)
def stub_enqueue(monkeypatch: pytest.MonkeyPatch) -> list[uuid.UUID]:
    calls: list[uuid.UUID] = []

    def _record(*, run_id: uuid.UUID, project_branch_id: uuid.UUID | None = None) -> None:
        calls.append(run_id)

    monkeypatch.setattr(
        "backend.workers.entity_embedding_reconcile.enqueue_entity_embedding_reconcile",
        _record,
    )
    return calls


def test_create_queues_a_reconcile_and_enqueues_the_actor(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    stub_enqueue: list[uuid.UUID],
) -> None:
    response = admin_client.post(_BASE, json={"project_id": str(project.id)})
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["status"] == EMBEDDING_RECONCILE_QUEUED
    assert body["progress"]["stage"] == "queued"
    assert stub_enqueue == [uuid.UUID(body["id"])]

    rows = db_session.exec(select(EntityEmbeddingReconcileRun)).all()
    assert len(rows) == 1
    assert rows[0].tenant_id == project.tenant_id


def test_a_second_reconcile_conflicts_with_the_live_one(
    admin_client: TestClient,
    project: Project,
    stub_enqueue: list[uuid.UUID],
) -> None:
    first = admin_client.post(_BASE, json={"project_id": str(project.id)})
    assert first.status_code == 202, first.text

    second = admin_client.post(_BASE, json={"project_id": str(project.id)})
    assert second.status_code == 409
    assert "already queued" in second.json()["detail"]
    assert len(stub_enqueue) == 1


def test_list_and_get_report_progress(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    created = admin_client.post(_BASE, json={"project_id": str(project.id)})
    run_id = created.json()["id"]

    row = db_session.get(EntityEmbeddingReconcileRun, uuid.UUID(run_id))
    row.status = EMBEDDING_RECONCILE_RUNNING
    row.progress = {"stage": "embedding", "entity_type": "person"}
    row.results = {"person": {"entities": 4, "embedded": 4}}
    db_session.add(row)
    db_session.commit()

    listing = admin_client.get(_BASE, params={"project_id": str(project.id)})
    assert listing.status_code == 200, listing.text
    assert [item["id"] for item in listing.json()] == [run_id]

    detail = admin_client.get(f"{_BASE}/{run_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["progress"]["entity_type"] == "person"
    assert detail.json()["results"] == {"person": {"entities": 4, "embedded": 4}}


def test_cancel_flips_a_queued_reconcile_and_then_conflicts(
    admin_client: TestClient,
    project: Project,
) -> None:
    created = admin_client.post(_BASE, json={"project_id": str(project.id)})
    run_id = created.json()["id"]

    cancelled = admin_client.post(f"{_BASE}/{run_id}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == EMBEDDING_RECONCILE_CANCELLED
    assert cancelled.json()["cancel_requested"] is True

    again = admin_client.post(f"{_BASE}/{run_id}/cancel")
    assert again.status_code == 409


def test_cancel_leaves_a_running_reconcile_for_the_worker_to_stop(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    created = admin_client.post(_BASE, json={"project_id": str(project.id)})
    run_id = created.json()["id"]
    row = db_session.get(EntityEmbeddingReconcileRun, uuid.UUID(run_id))
    row.status = EMBEDDING_RECONCILE_RUNNING
    db_session.add(row)
    db_session.commit()

    cancelled = admin_client.post(f"{_BASE}/{run_id}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    # Still running: the worker persists the terminal state after it observes
    # the flag, so the operator never sees "cancelled" while work continues.
    assert cancelled.json()["status"] == EMBEDDING_RECONCILE_RUNNING
    assert cancelled.json()["cancel_requested"] is True


def test_a_terminal_reconcile_cannot_be_cancelled(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    created = admin_client.post(_BASE, json={"project_id": str(project.id)})
    run_id = created.json()["id"]
    row = db_session.get(EntityEmbeddingReconcileRun, uuid.UUID(run_id))
    row.status = EMBEDDING_RECONCILE_SUCCEEDED
    db_session.add(row)
    db_session.commit()

    response = admin_client.post(f"{_BASE}/{run_id}/cancel")
    assert response.status_code == 409
    assert "cannot be cancelled" in response.json()["detail"]


def test_a_reconcile_outside_the_callers_tenant_is_not_found(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    created = admin_client.post(_BASE, json={"project_id": str(project.id)})
    run_id = created.json()["id"]
    row = db_session.get(EntityEmbeddingReconcileRun, uuid.UUID(run_id))
    row.tenant_id = uuid.uuid4()
    db_session.add(row)
    db_session.commit()

    assert admin_client.get(f"{_BASE}/{run_id}").status_code == 404
    assert admin_client.post(f"{_BASE}/{run_id}/cancel").status_code == 404


def test_unknown_reconcile_is_not_found(admin_client: TestClient) -> None:
    assert admin_client.get(f"{_BASE}/{uuid.uuid4()}").status_code == 404
