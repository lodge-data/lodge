"""Async entity-resolution run API: POST queues, the worker executes.

POST /api/admin/entity-resolution-runs no longer runs the pipeline inline (a
16K-entity corpus outlives any HTTP timeout); it persists a queued run row and
enqueues the ``entity_resolution`` actor. These tests stub the enqueue and then
drive the worker-side executor inline to completion.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

import backend.modules.ontology.identity_resolution.runs.run_maintenance as run_maintenance
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_CANCELLED,
    RESOLUTION_RUN_CANCELLING,
    RESOLUTION_RUN_FAILED,
    RESOLUTION_RUN_PENDING,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.runs.automatic_run_promotion import (
    promote_pending_resolution_run,
)
from backend.modules.ontology.identity_resolution.runs.run_dispatch import (
    execute_queued_resolution_run,
)
from backend.modules.ontology.identity_resolution.runs.run_requests import (
    create_queued_resolution_run,
)

pytestmark = pytest.mark.integration

_BASE = "/api/admin/entity-resolution-runs"

_ACTIVATION_GATE_CONFIG = {
    "enabled": True,
    "source_definition_required": False,
    "fail_on_candidate_truncation": True,
}


@pytest.fixture(autouse=True)
def stub_enqueue(monkeypatch: pytest.MonkeyPatch) -> list[uuid.UUID]:
    """Record enqueue calls instead of dispatching to the (absent) broker."""
    calls: list[uuid.UUID] = []

    def _record(*, run_id: uuid.UUID) -> None:
        calls.append(run_id)

    import backend.api.admin_entity.resolution_runs as routes

    monkeypatch.setattr(routes, "enqueue_entity_resolution_run", _record)
    return calls


@pytest.fixture(autouse=True)
def _skip_post_commit_vacuum(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        run_maintenance,
        "maintain_committed_identity_resolution_run_tables",
        lambda _session: None,
    )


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
        splink_blocking_config={
            "allow_sql_only_blocking": True,
            "max_block_size": 10,
            "max_candidate_pairs": 100,
        },
        candidate_storage_policy={"retain_decision_candidates": True},
        qa_sample_size=5,
        activation_gate_config=_ACTIVATION_GATE_CONFIG,
    )
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name="Acme Corporation",
            aliases=[],
            properties={},
            mention_count=1,
        )
        for _ in range(2)
    ]
    session.add_all([contract, *entities])
    session.commit()
    return contract


def test_create_returns_queued_run_and_enqueues_the_actor(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    install_fake_adjudicator,
    stub_enqueue: list[uuid.UUID],
) -> None:
    install_fake_adjudicator()
    contract = _contract(db_session, project)

    response = admin_client.post(
        _BASE,
        json={
            "project_id": str(project.id),
            "contract_id": str(contract.id),
            "apply_auto_merge": True,
        },
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "queued"
    assert body["progress"] == {}
    assert body["counts"] == {}
    assert body["started_at"] is None
    assert stub_enqueue == [uuid.UUID(body["id"])]

    listed = admin_client.get(_BASE, params={"project_id": str(project.id)})
    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()] == [body["id"]]
    assert listed.json()[0]["status"] == "queued"


def test_list_groups_cycle_passes_under_the_root_run(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    install_fake_adjudicator,
) -> None:
    install_fake_adjudicator()
    contract = _contract(db_session, project)
    root = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status=RESOLUTION_RUN_FAILED,
    )
    db_session.add(root)
    db_session.flush()
    child = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status=RESOLUTION_RUN_FAILED,
        metadata_json={"resolution_cycle": {"cycle_run_id": str(root.id)}},
    )
    db_session.add(child)
    db_session.commit()

    grouped = admin_client.get(_BASE, params={"project_id": str(project.id)})
    expanded = admin_client.get(
        _BASE,
        params={"project_id": str(project.id), "include_cycle_passes": True},
    )

    assert grouped.status_code == 200
    assert [row["id"] for row in grouped.json()] == [str(root.id)]
    assert expanded.status_code == 200
    assert {row["id"] for row in expanded.json()} == {str(root.id), str(child.id)}


def test_queued_run_executes_to_completion_via_the_worker_path(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    session_factory,
    install_fake_adjudicator,
    stub_enqueue: list[uuid.UUID],
) -> None:
    install_fake_adjudicator()
    contract = _contract(db_session, project)
    created = admin_client.post(
        _BASE,
        json={"project_id": str(project.id), "contract_id": str(contract.id)},
    )
    assert created.status_code == 201, created.text
    run_id = uuid.UUID(created.json()["id"])
    assert stub_enqueue == [run_id]

    # Drive the actor's executor inline against the enqueued run id.
    result = execute_queued_resolution_run(
        db_session,
        run_id=run_id,
        progress_session_factory=session_factory,
    )

    assert result is not None
    detail = admin_client.get(f"{_BASE}/{run_id}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["status"] == "completed"
    assert body["counts"]["auto_merge"] == 1
    assert body["progress"]["stage"] == "finalize"
    assert body["progress"]["stage_index"] == body["progress"]["stage_total"]


def test_create_without_contract_or_type_is_422(
    admin_client: TestClient,
    project: Project,
    install_fake_adjudicator,
    stub_enqueue: list[uuid.UUID],
) -> None:
    install_fake_adjudicator()
    response = admin_client.post(_BASE, json={"project_id": str(project.id)})
    assert response.status_code == 422
    assert stub_enqueue == []


def test_restart_requires_full_auto_applied_convergence(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    install_fake_adjudicator,
    stub_enqueue: list[uuid.UUID],
) -> None:
    install_fake_adjudicator()
    contract = _contract(db_session, project)

    response = admin_client.post(
        _BASE,
        json={
            "project_id": str(project.id),
            "contract_id": str(contract.id),
            "apply_auto_merge": False,
            "run_to_convergence": False,
            "restart_project_from_source": True,
            "restart_confirmation": "RESET_ALL_PROJECT_RESOLUTION_STATE",
        },
    )

    assert response.status_code == 422
    assert "restart_project_from_source" in response.text
    assert stub_enqueue == []


def test_restart_requires_explicit_destructive_confirmation(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    install_fake_adjudicator,
    stub_enqueue: list[uuid.UUID],
) -> None:
    install_fake_adjudicator()
    contract = _contract(db_session, project)

    response = admin_client.post(
        _BASE,
        json={
            "project_id": str(project.id),
            "contract_id": str(contract.id),
            "apply_auto_merge": True,
            "restart_project_from_source": True,
        },
    )

    assert response.status_code == 422
    assert "RESET_ALL_PROJECT_RESOLUTION_STATE" in response.text
    assert stub_enqueue == []


def test_create_without_adjudicator_queues_a_review_run(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    stub_enqueue: list[uuid.UUID],
) -> None:
    # No served M3 and no configured chat agent: the run is still queued, and
    # its engine says people will decide the pairs instead of a model.
    import backend.modules.ontology.identity_resolution.runs.runs as resolution_runs

    monkeypatch.setattr(resolution_runs, "learned_scorer_remote_url", lambda: None)
    monkeypatch.setattr(resolution_runs, "adjudicator_available", lambda _session: False)
    contract = _contract(db_session, project)
    response = admin_client.post(
        _BASE,
        json={"project_id": str(project.id), "contract_id": str(contract.id)},
    )
    assert response.status_code in {200, 201, 202}, response.text
    assert response.json()["engine"] == "human_review"
    assert len(stub_enqueue) == 1


def test_cancel_queued_run_flips_to_cancelled_and_the_worker_drops_it(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    install_fake_adjudicator,
    stub_enqueue: list[uuid.UUID],
) -> None:
    install_fake_adjudicator()
    contract = _contract(db_session, project)
    created = admin_client.post(
        _BASE,
        json={"project_id": str(project.id), "contract_id": str(contract.id)},
    )
    assert created.status_code == 201, created.text
    run_id = uuid.UUID(created.json()["id"])

    cancelled = admin_client.post(f"{_BASE}/{run_id}/cancel")

    assert cancelled.status_code == 200, cancelled.text
    body = cancelled.json()
    assert body["status"] == "cancelled"
    assert body["progress"]["stage"] == "cancelled"
    assert body["completed_at"] is not None
    # The already-enqueued message arrives later: the queued-status guard drops it.
    assert execute_queued_resolution_run(db_session, run_id=run_id) is None
    still_cancelled = db_session.get(EntityResolutionRun, run_id)
    assert still_cancelled is not None
    assert still_cancelled.status == RESOLUTION_RUN_CANCELLED
    # Terminal without the worker ever running it, so the route is the only
    # place the cancellation can be announced to a waiting consumer.
    cancelled_events = db_session.exec(
        select(DomainEvent)
        .where(col(DomainEvent.verb) == "entity.resolution.run.cancelled")
        .where(col(DomainEvent.asset_id) == run_id)
    ).all()
    assert len(cancelled_events) == 1
    assert cancelled_events[0].payload["status"] == RESOLUTION_RUN_CANCELLED


def test_cancel_pending_follow_up_flips_to_cancelled_and_promotion_skips_it(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    install_fake_adjudicator,
) -> None:
    install_fake_adjudicator()
    contract = _contract(db_session, project)
    pending = create_queued_resolution_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        status=RESOLUTION_RUN_PENDING,
    )
    db_session.commit()

    cancelled = admin_client.post(f"{_BASE}/{pending.id}/cancel")

    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    assert (
        promote_pending_resolution_run(
            db_session, project_id=project.id, entity_type_name=contract.entity_type_name
        )
        is None
    )


def test_retry_failed_run_preserves_committed_passes_and_requeues(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    install_fake_adjudicator,
    stub_enqueue: list[uuid.UUID],
) -> None:
    install_fake_adjudicator()
    contract = _contract(db_session, project)
    created = admin_client.post(
        _BASE,
        json={"project_id": str(project.id), "contract_id": str(contract.id)},
    )
    assert created.status_code == 201, created.text
    run_id = uuid.UUID(created.json()["id"])
    run = db_session.get(EntityResolutionRun, run_id)
    assert run is not None
    run.status = RESOLUTION_RUN_FAILED
    run.error_text = "transient checkpoint failure"
    run.completed_at = run.updated_at
    run.metadata_json = {
        **dict(run.metadata_json or {}),
        "resolution_cycle": {
            "state": "running",
            "passes": [{"pass_number": 1, "run_id": str(uuid.uuid4())}],
        },
    }
    db_session.add(run)
    db_session.commit()

    retried = admin_client.post(f"{_BASE}/{run_id}/retry")

    assert retried.status_code == 200, retried.text
    body = retried.json()
    assert body["status"] == "queued"
    assert body["error_text"] is None
    assert body["completed_at"] is None
    assert body["progress"] == {
        "stage": "queued",
        "detail": {"completed_passes": 1},
    }
    assert body["metadata_json"]["resolution_cycle"]["state"] == "queued"
    assert len(body["metadata_json"]["resolution_cycle"]["passes"]) == 1
    assert stub_enqueue == [run_id, run_id]


def test_retry_rejects_non_failed_run(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    install_fake_adjudicator,
) -> None:
    install_fake_adjudicator()
    contract = _contract(db_session, project)
    created = admin_client.post(
        _BASE,
        json={"project_id": str(project.id), "contract_id": str(contract.id)},
    )
    run_id = created.json()["id"]

    retried = admin_client.post(f"{_BASE}/{run_id}/retry")

    assert retried.status_code == 409
    assert "queued" in retried.json()["detail"]


def test_cancel_mid_scoring_aborts_cooperatively(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.modules.ontology.identity_resolution.candidates.candidates as rc
    import backend.modules.ontology.identity_resolution.runs.runs as rr
    from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
        RESOLUTION_ENGINE_LLM_JUDGE,
        PairResolutionResult,
    )
    from backend.modules.ontology.identity_resolution.outcomes import (
        SAME_ENTITY,
        PairResolution,
    )

    monkeypatch.setattr(rr, "adjudicator_available", lambda _session: True)
    contract = _contract(db_session, project)
    created = admin_client.post(
        _BASE,
        json={"project_id": str(project.id), "contract_id": str(contract.id)},
    )
    assert created.status_code == 201, created.text
    run_id = uuid.UUID(created.json()["id"])

    def _judge_with_operator_cancel(
        _session,
        *,
        entities,
        pair_keys,
        on_scored=None,
        checkpoint_store=None,
        tenant_id=None,
    ):
        # An operator cancels while pairs are scoring. Production flips the
        # status from the API's own session; the shared test session makes
        # the committed flip visible to the reporter's probe the same way.
        run_row = db_session.get(EntityResolutionRun, run_id)
        assert run_row is not None
        run_row.status = RESOLUTION_RUN_CANCELLING
        db_session.add(run_row)
        db_session.commit()
        outcomes = {key: PairResolution(SAME_ENTITY, 1.0) for key in pair_keys}
        if on_scored is not None:
            # The reporter's throttled write probes the status and raises.
            on_scored(len(pair_keys))
        return PairResolutionResult(outcomes=outcomes, scoring_backend=RESOLUTION_ENGINE_LLM_JUDGE)

    monkeypatch.setattr(rc, "run_llm_judge_pair_scores", _judge_with_operator_cancel)

    result = execute_queued_resolution_run(
        db_session,
        run_id=run_id,
        progress_session_factory=session_factory,
    )

    assert result is None
    detail = admin_client.get(f"{_BASE}/{run_id}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["status"] == "cancelled"
    assert body["progress"]["stage"] == "cancelled"
    assert body["counts"] == {}, "an aborted run must not report completion counts"
    # Partial work follows the failure-path semantics: the pipeline transaction
    # rolled back, so no candidates from the aborted run were persisted.
    remaining = db_session.exec(
        select(EntityResolutionCandidate).where(col(EntityResolutionCandidate.run_id) == run_id)
    ).all()
    assert remaining == []


def test_cancel_terminal_run_conflicts_and_unknown_is_404(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    install_fake_adjudicator,
) -> None:
    install_fake_adjudicator()
    contract = _contract(db_session, project)
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status="completed",
        engine="llm_judge",
    )
    db_session.add(run)
    db_session.commit()

    conflict = admin_client.post(f"{_BASE}/{run.id}/cancel")
    assert conflict.status_code == 409
    assert "completed" in conflict.json()["detail"]

    missing = admin_client.post(f"{_BASE}/{uuid.uuid4()}/cancel")
    assert missing.status_code == 404
