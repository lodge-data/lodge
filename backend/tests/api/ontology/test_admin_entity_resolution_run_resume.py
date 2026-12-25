from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.entity_resolution_checkpoints import EntityResolutionRunLease
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_RUNNING,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration

_BASE = "/api/admin/entity-resolution-runs"


@pytest.fixture(autouse=True)
def stub_enqueue(monkeypatch: pytest.MonkeyPatch) -> list[uuid.UUID]:
    calls: list[uuid.UUID] = []

    def _record(*, run_id: uuid.UUID) -> None:
        calls.append(run_id)

    import backend.api.admin_entity.resolution_run_resume as resume_routes
    import backend.api.admin_entity.resolution_runs as run_routes

    monkeypatch.setattr(run_routes, "enqueue_entity_resolution_run", _record)
    monkeypatch.setattr(resume_routes, "enqueue_entity_resolution_run", _record)
    return calls


def _contract(session: Session, project: Project) -> EntityResolutionContract:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        version=1,
        enabled=True,
        strategy="probabilistic_auto",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        splink_blocking_config={
            "blocking_rules": ["embedding_ann"],
            "embedding_model_version": "m2-test",
            "embedding_top_k": 64,
            "max_block_size": 10,
            "max_candidate_pairs": 100,
        },
        activation_gate_config={"enabled": True, "source_definition_required": False},
    )
    session.add(contract)
    session.commit()
    return contract


def _interrupted_run(
    client: TestClient,
    session: Session,
    *,
    project: Project,
    contract: EntityResolutionContract,
) -> uuid.UUID:
    created = client.post(
        _BASE,
        json={"project_id": str(project.id), "contract_id": str(contract.id)},
    )
    assert created.status_code == 201, created.text
    run_id = uuid.UUID(created.json()["id"])
    run = session.get(EntityResolutionRun, run_id)
    assert run is not None
    run.status = RESOLUTION_RUN_RUNNING
    run.metadata_json = {
        **dict(run.metadata_json or {}),
        "resolution_cycle": {"state": "running", "passes": [{"pass_number": 1}]},
    }
    session.add(run)
    session.commit()
    return run_id


def test_resume_interrupted_run_records_tuning_and_requeues(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    install_fake_adjudicator,
    stub_enqueue: list[uuid.UUID],
) -> None:
    install_fake_adjudicator()
    contract = _contract(db_session, project)
    run_id = _interrupted_run(
        admin_client,
        db_session,
        project=project,
        contract=contract,
    )

    response = admin_client.post(
        f"{_BASE}/{run_id}/resume",
        json={"embedding_reservoir_ceiling": 64},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "queued"
    assert body["progress"] == {
        "stage": "queued",
        "detail": {"completed_passes": 1},
    }
    tuning = body["metadata_json"]["runtime_tuning"]
    assert tuning["embedding_reservoir_ceiling"] == 64
    assert tuning["updated_by"] is not None
    assert body["metadata_json"]["runtime_tuning_history"] == [tuning]
    assert body["metadata_json"]["resolution_cycle"]["state"] == "queued"
    assert stub_enqueue == [run_id, run_id]


def test_resume_rejects_a_run_with_a_live_worker_lease(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    install_fake_adjudicator,
) -> None:
    install_fake_adjudicator()
    contract = _contract(db_session, project)
    run_id = _interrupted_run(
        admin_client,
        db_session,
        project=project,
        contract=contract,
    )
    now = utcnow()
    db_session.add(
        EntityResolutionRunLease(
            run_id=run_id,
            lease_token=uuid.uuid4(),
            claimed_at=now,
            heartbeat_at=now,
            expires_at=now + timedelta(minutes=5),
            attempt_count=1,
        )
    )
    db_session.commit()

    response = admin_client.post(
        f"{_BASE}/{run_id}/resume",
        json={"embedding_reservoir_ceiling": 64},
    )

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "entity resolution run still has an active worker lease"
