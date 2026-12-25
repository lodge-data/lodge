"""Recovery must reuse committed adjudication without replaying graph writes."""

import uuid
from copy import deepcopy
from types import SimpleNamespace

import pytest
from sqlmodel import select

from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.identity_resolution import EntityGraphRevision, EntityResolutionRun
from backend.modules.ontology.identity_resolution import ensure_baseline_entity_graph_revision
from backend.modules.ontology.identity_resolution.runs.repair_receipts import has_committed_repair
from backend.modules.ontology.identity_resolution.runs.run_dispatch import (
    execute_queued_resolution_run,
)
from backend.modules.ontology.identity_resolution.runs.run_failures import (
    persist_failed_resolution_run,
)
from backend.modules.ontology.resolution.decision_adjudication_batch import (
    create_queued_batch_adjudication_run,
)
from backend.modules.ontology.resolution.decision_errors import InvalidResolutionDecisionError
from backend.tests.unit.ontology.test_resolution_decision_batch_adjudication import (
    _entity,
    _proposed_decision,
    _source_run,
)

pytestmark = pytest.mark.unit


def _completed_adjudication(session, project):
    left = _entity(session, project, "First organization")
    right = _entity(session, project, "Alias organization")
    decision = _proposed_decision(session, project, left, right, _source_run(session, project))
    ensure_baseline_entity_graph_revision(
        session, tenant_id=project.tenant_id, project_id=project.id
    )
    run = create_queued_batch_adjudication_run(
        session,
        accept_decision_ids=[decision.id],
        reject_decision_ids=[],
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        note="Reviewed source evidence.",
    )
    session.commit()
    execute_queued_resolution_run(session, run_id=run.id)
    session.refresh(run)
    session.refresh(decision)
    assert run.status == "completed"
    return run, decision


def test_normal_retry_finalizes_committed_result_without_reapplying(
    admin_client, db_session, project, monkeypatch
):
    run, decision = _completed_adjudication(db_session, project)
    later_decision = _proposed_decision(
        db_session,
        project,
        _entity(db_session, project, "Second organization"),
        _entity(db_session, project, "Second alias"),
        db_session.get(EntityResolutionRun, decision.resolution_run_id),
    )
    later_run = create_queued_batch_adjudication_run(
        db_session,
        accept_decision_ids=[later_decision.id],
        reject_decision_ids=[],
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        note="A subsequent adjudication must remain active.",
    )
    db_session.commit()
    execute_queued_resolution_run(db_session, run_id=later_run.id)
    db_session.refresh(later_run)
    active_id = uuid.UUID(later_run.metadata_json["adjudication"]["revision_id"])
    revision_ids = set(db_session.exec(select(EntityGraphRevision.id)).all())
    decided_at = decision.decided_at
    receipt = deepcopy(run.metadata_json["adjudication"])
    counts = dict(run.counts)
    persist_failed_resolution_run(
        db_session, run=run, error=RuntimeError("delivery failed after commit")
    )
    db_session.refresh(run)
    assert run.status == "failed"
    assert run.metadata_json["adjudication"] == receipt
    queued = []
    monkeypatch.setattr(
        "backend.api.admin_entity.resolution_runs.enqueue_entity_resolution_run",
        lambda *, run_id: queued.append(run_id),
    )
    response = admin_client.post(f"/api/admin/entity-resolution-runs/{run.id}/retry")
    assert response.status_code == 200, response.text
    assert queued == [run.id]

    def replay_forbidden(*args, **kwargs):
        pytest.fail("A committed result must not adjudicate decisions again")

    monkeypatch.setattr(
        "backend.modules.ontology.resolution.decision_adjudication_batch.adjudicate_proposed_decisions",
        replay_forbidden,
    )
    execute_queued_resolution_run(db_session, run_id=run.id)
    db_session.refresh(run)
    db_session.refresh(decision)
    assert run.status == "completed"
    assert run.error_text is None
    assert run.counts == counts
    assert run.metadata_json["adjudication"] == receipt
    assert decision.decided_at == decided_at
    assert set(db_session.exec(select(EntityGraphRevision.id)).all()) == revision_ids
    assert db_session.get(EntityGraphRevision, active_id).status == "active"

    def completion_events():
        return db_session.exec(
            select(DomainEvent.id).where(
                DomainEvent.asset_id == run.id,
                DomainEvent.verb == "entity.resolution.run.completed",
            )
        ).all()

    assert len(completion_events()) == 2
    # Another queue delivery is harmless once the recovered run is terminal.
    execute_queued_resolution_run(db_session, run_id=run.id)
    db_session.refresh(run)
    assert run.status == "completed"
    assert len(completion_events()) == 2


def test_retry_with_changed_verdicts_fails_without_applying(db_session, project, monkeypatch):
    run, decision = _completed_adjudication(db_session, project)
    metadata = deepcopy(run.metadata_json)
    metadata["requested"]["accept_decision_ids"] = []
    metadata["requested"]["reject_decision_ids"] = [str(decision.id)]
    run.metadata_json = metadata
    run.status = "queued"
    db_session.add(run)
    db_session.commit()

    def replay_forbidden(*args, **kwargs):
        pytest.fail("An invalid completion receipt must fail closed before applying")

    monkeypatch.setattr(
        "backend.modules.ontology.resolution.decision_adjudication_batch.adjudicate_proposed_decisions",
        replay_forbidden,
    )
    with pytest.raises(InvalidResolutionDecisionError, match="cannot be verified"):
        execute_queued_resolution_run(db_session, run_id=run.id)
    db_session.refresh(run)
    db_session.refresh(decision)
    assert run.status == "failed"
    assert decision.status == "accepted"


@pytest.mark.parametrize(
    "field,value",
    [
        ("tenant_id", uuid.uuid4()),
        ("project_id", uuid.uuid4()),
        ("project_branch_id", uuid.uuid4()),
        ("revision_number", 99),
        ("activated_at", None),
        ("source_kind", "baseline"),
    ],
)
def test_completion_requires_an_activated_revision_in_the_same_scope(field, value):
    decision_id = str(uuid.uuid4())
    revision = SimpleNamespace(
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        project_branch_id=None,
        revision_number=2,
        activated_at=object(),
        source_kind="operator_repair",
        metadata_json={"accepted_decision_ids": [decision_id], "rejected_decision_ids": []},
    )
    run = SimpleNamespace(
        tenant_id=revision.tenant_id,
        project_id=revision.project_id,
        project_branch_id=revision.project_branch_id,
        metadata_json={
            "requested": {
                "job_kind": "decision_adjudication_batch",
                "accept_decision_ids": [decision_id],
                "reject_decision_ids": [],
            },
            "adjudication": {
                "state": "completed",
                "revision_id": str(uuid.uuid4()),
                "revision_number": 2,
            },
        },
    )
    session = SimpleNamespace(get=lambda *args: revision)
    assert has_committed_repair(session, run)
    setattr(revision, field, value)
    with pytest.raises(InvalidResolutionDecisionError, match="cannot be verified"):
        has_committed_repair(session, run)


@pytest.mark.parametrize(
    "kind,group,proof_field",
    [
        ("decision_repair", "repair", "corrected_decision_id"),
        ("decision_restore", "restore", "corrected_decision_id"),
        ("decision_repair_batch", "repair", "corrected_decision_ids"),
        ("decision_restore_batch", "restore", "restored_decision_ids"),
    ],
)
def test_repair_and_restore_receipts_require_the_original_decisions(kind, group, proof_field):
    decision_id = str(uuid.uuid4())
    batch = kind.endswith("_batch")
    requested = {
        "job_kind": kind,
        "decision_ids" if batch else "decision_id": [decision_id] if batch else decision_id,
    }
    revision = SimpleNamespace(
        tenant_id=None,
        project_id=uuid.uuid4(),
        project_branch_id=None,
        revision_number=3,
        activated_at=object(),
        source_kind="operator_repair",
        metadata_json={proof_field: [decision_id] if batch else decision_id},
    )
    run = SimpleNamespace(
        tenant_id=None,
        project_id=revision.project_id,
        project_branch_id=None,
        metadata_json={
            "requested": requested,
            group: {"state": "completed", "revision_id": str(uuid.uuid4()), "revision_number": 3},
        },
    )
    session = SimpleNamespace(get=lambda *args: revision)
    assert has_committed_repair(session, run)
    revision.metadata_json[proof_field] = [] if batch else str(uuid.uuid4())
    with pytest.raises(InvalidResolutionDecisionError, match="cannot be verified"):
        has_committed_repair(session, run)
