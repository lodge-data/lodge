from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from sqlmodel import Session, col, select

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_FAILED,
    RESOLUTION_RUN_QUEUED,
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

    import backend.api.admin_entity.resolution_runs as routes

    monkeypatch.setattr(routes, "enqueue_entity_resolution_run", _record)
    return calls


def _contract(session: Session, project: Project) -> EntityResolutionContract:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        version=1,
        enabled=True,
        strategy="probabilistic_auto",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        splink_blocking_config={"max_block_size": 10, "max_candidate_pairs": 100},
        activation_gate_config={"enabled": True, "source_definition_required": False},
    )
    session.add(contract)
    session.commit()
    return contract


def _create_run(
    client: TestClient,
    *,
    project_id: uuid.UUID,
    contract_id: uuid.UUID,
) -> Response:
    return client.post(
        _BASE,
        json={"project_id": str(project_id), "contract_id": str(contract_id)},
    )


def test_create_rejects_a_second_active_root_without_enqueuing(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    install_fake_adjudicator,
    stub_enqueue: list[uuid.UUID],
) -> None:
    install_fake_adjudicator()
    contract = _contract(db_session, project)

    first = _create_run(admin_client, project_id=project.id, contract_id=contract.id)
    second = _create_run(admin_client, project_id=project.id, contract_id=contract.id)

    assert first.status_code == 201, first.text
    assert second.status_code == 409, second.text
    assert second.json()["detail"] == (
        "An entity resolution run is already active for this contract."
    )
    assert stub_enqueue == [uuid.UUID(first.json()["id"])]
    runs = db_session.exec(
        select(EntityResolutionRun).where(col(EntityResolutionRun.contract_id) == contract.id)
    ).all()
    assert [run.id for run in runs] == [uuid.UUID(first.json()["id"])]


def test_active_root_allows_repairs_and_fixpoint_child_passes(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    install_fake_adjudicator,
) -> None:
    install_fake_adjudicator()
    contract = _contract(db_session, project)
    active = _create_run(admin_client, project_id=project.id, contract_id=contract.id)
    assert active.status_code == 201, active.text
    repair = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status=RESOLUTION_RUN_QUEUED,
        engine="graph_repair",
    )
    child = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status=RESOLUTION_RUN_QUEUED,
        engine="learned_cross_encoder",
        metadata_json={"resolution_cycle": {"cycle_run_id": active.json()["id"]}},
    )
    db_session.add_all([repair, child])

    db_session.commit()

    assert db_session.get(EntityResolutionRun, repair.id) is not None
    assert db_session.get(EntityResolutionRun, child.id) is not None


def test_retry_rejects_conflicting_active_root_without_enqueuing(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    install_fake_adjudicator,
    stub_enqueue: list[uuid.UUID],
) -> None:
    install_fake_adjudicator()
    contract = _contract(db_session, project)
    active = _create_run(admin_client, project_id=project.id, contract_id=contract.id)
    assert active.status_code == 201, active.text
    failed = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status=RESOLUTION_RUN_FAILED,
        engine="llm_judge",
    )
    db_session.add(failed)
    db_session.commit()

    response = admin_client.post(f"{_BASE}/{failed.id}/retry")

    assert response.status_code == 409, response.text
    db_session.expire_all()
    persisted = db_session.get(EntityResolutionRun, failed.id)
    assert persisted is not None
    assert persisted.status == RESOLUTION_RUN_FAILED
    assert stub_enqueue == [uuid.UUID(active.json()["id"])]
