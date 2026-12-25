"""Restart durability for identity-resolution scorer work and worker claims."""

from __future__ import annotations

import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from sqlmodel import Session, select

from backend.core.ops.tasks.system.entity_resolution_recovery import (
    _finalize_stale_cancelling_runs,
)
from backend.models.base import utcnow
from backend.models.knowledge.entity_resolution_checkpoints import (
    EntityResolutionRunLease,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_CANCELLED,
    RESOLUTION_RUN_CANCELLING,
    RESOLUTION_RUN_QUEUED,
    RESOLUTION_RUN_RUNNING,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.ontology.identity_resolution.durable_checkpoints import (
    CHECKPOINT_CANDIDATE_PARTITION,
    CHECKPOINT_CODEX_PACKET,
    ResolutionCheckpointError,
    ResolutionCheckpointStore,
)
from backend.modules.ontology.identity_resolution.runs.run_leases import (
    ResolutionRunLeaseLost,
    assert_resolution_run_lease,
    claim_resolution_run,
    heartbeat_resolution_run,
    stale_resolution_run_ids,
)

pytestmark = pytest.mark.integration


def _queued_run(session: Session, project: Project) -> EntityResolutionRun:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        version=1,
        enabled=True,
        strategy="deterministic_only",
    )
    session.add(contract)
    session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status=RESOLUTION_RUN_QUEUED,
    )
    session.add(run)
    session.commit()
    return run


def test_checkpoint_survives_the_pipeline_transaction_rollback(
    db_session: Session,
    session_factory,
    project: Project,
    tmp_path: Path,
) -> None:
    run = _queued_run(db_session, project)
    storage = LocalFilesystemBackend(tmp_path)
    first_process = ResolutionCheckpointStore(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=run.id,
        session_factory=session_factory,
        storage=storage,
    )
    digest = "a" * 64
    payload = {"results": [["pair", "same_entity", 0.99]]}

    first_process.save(
        kind=CHECKPOINT_CODEX_PACKET,
        input_digest=digest,
        payload=payload,
        row_count=1,
        metadata={"model_identity": "m3-v148"},
    )
    db_session.rollback()

    resumed_process = ResolutionCheckpointStore(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=run.id,
        session_factory=session_factory,
        storage=storage,
    )
    assert resumed_process.load(kind=CHECKPOINT_CODEX_PACKET, input_digest=digest) == payload

    artifact = next(tmp_path.rglob("*.json.gz"))
    artifact.unlink()
    assert resumed_process.load(kind=CHECKPOINT_CODEX_PACKET, input_digest=digest) is None
    resumed_process.save(
        kind=CHECKPOINT_CODEX_PACKET,
        input_digest=digest,
        payload=payload,
        row_count=1,
        metadata={"model_identity": "m3-v148"},
    )

    artifact = next(tmp_path.rglob("*.json.gz"))
    artifact.write_bytes(b"corrupt")
    with pytest.raises(ResolutionCheckpointError, match="checksum"):
        resumed_process.load(kind=CHECKPOINT_CODEX_PACKET, input_digest=digest)


def test_candidate_partition_checkpoint_survives_pipeline_rollback(
    db_session: Session,
    session_factory,
    project: Project,
    tmp_path: Path,
) -> None:
    run = _queued_run(db_session, project)
    store = ResolutionCheckpointStore(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=run.id,
        session_factory=session_factory,
        storage=LocalFilesystemBackend(tmp_path),
    )
    digest = "b" * 64
    payload = {
        "schema": "lodge.entity_resolution.candidate_partition.v1",
        "fresh_pair_count": 2,
        "results": "compact-pair-state",
    }

    store.save(
        kind=CHECKPOINT_CANDIDATE_PARTITION,
        input_digest=digest,
        payload=payload,
        row_count=2,
    )
    db_session.rollback()

    assert (
        store.load(
            kind=CHECKPOINT_CANDIDATE_PARTITION,
            input_digest=digest,
        )
        == payload
    )


def test_expired_lease_is_reclaimed_and_old_worker_is_fenced(
    db_session: Session,
    project: Project,
) -> None:
    run = _queued_run(db_session, project)
    first_token = uuid.uuid4()
    second_token = uuid.uuid4()

    assert run.id in stale_resolution_run_ids(db_session)
    assert (
        claim_resolution_run(
            db_session,
            run_id=run.id,
            lease_token=first_token,
        )
        is not None
    )
    assert (
        claim_resolution_run(
            db_session,
            run_id=run.id,
            lease_token=second_token,
        )
        is None
    )

    lease = db_session.get(EntityResolutionRunLease, run.id)
    assert lease is not None
    lease.expires_at = utcnow() - timedelta(seconds=1)
    db_session.add(lease)
    run.status = "running"
    db_session.add(run)
    db_session.commit()
    assert run.id in stale_resolution_run_ids(db_session)

    assert (
        claim_resolution_run(
            db_session,
            run_id=run.id,
            lease_token=second_token,
        )
        is not None
    )
    with pytest.raises(ResolutionRunLeaseLost):
        heartbeat_resolution_run(
            db_session,
            run_id=run.id,
            lease_token=first_token,
        )
    assert_resolution_run_lease(
        db_session,
        run_id=run.id,
        lease_token=second_token,
    )


def test_inline_cycle_run_is_not_recovered_or_claimed(
    db_session: Session,
    project: Project,
) -> None:
    root = _queued_run(db_session, project)
    child = EntityResolutionRun(
        tenant_id=root.tenant_id,
        project_id=root.project_id,
        contract_id=root.contract_id,
        contract_version=root.contract_version,
        entity_type_name=root.entity_type_name,
        status=RESOLUTION_RUN_RUNNING,
        metadata_json={"resolution_cycle": {"cycle_run_id": str(root.id)}},
    )
    db_session.add(child)
    db_session.commit()

    stale_run_ids = stale_resolution_run_ids(db_session)
    assert root.id in stale_run_ids
    assert child.id not in stale_run_ids
    assert (
        claim_resolution_run(
            db_session,
            run_id=child.id,
            lease_token=uuid.uuid4(),
        )
        is None
    )
    assert db_session.get(EntityResolutionRunLease, child.id) is None


def test_stale_cancelling_run_is_terminalized_without_redispatch(
    db_session: Session,
    project: Project,
) -> None:
    run = _queued_run(db_session, project)
    lease_token = uuid.uuid4()
    assert (
        claim_resolution_run(
            db_session,
            run_id=run.id,
            lease_token=lease_token,
        )
        is not None
    )
    lease = db_session.get(EntityResolutionRunLease, run.id)
    assert lease is not None
    lease.expires_at = utcnow() - timedelta(seconds=1)
    run.status = RESOLUTION_RUN_CANCELLING
    run.metadata_json = {"resolution_cycle": {"cycle_run_id": str(uuid.uuid4())}}
    db_session.add(lease)
    db_session.add(run)
    db_session.commit()

    assert _finalize_stale_cancelling_runs(db_session) == 1

    db_session.refresh(run)
    assert run.status == RESOLUTION_RUN_CANCELLED
    assert run.completed_at is not None
    assert run.progress["stage"] == "cancelled"
    assert db_session.get(EntityResolutionRunLease, run.id) is None


def test_live_cancelling_run_waits_for_its_worker(
    db_session: Session,
    project: Project,
) -> None:
    run = _queued_run(db_session, project)
    assert (
        claim_resolution_run(
            db_session,
            run_id=run.id,
            lease_token=uuid.uuid4(),
        )
        is not None
    )
    run.status = RESOLUTION_RUN_CANCELLING
    db_session.add(run)
    db_session.commit()

    assert _finalize_stale_cancelling_runs(db_session) == 0
    db_session.refresh(run)
    assert run.status == RESOLUTION_RUN_CANCELLING


def test_reaped_run_announces_itself_so_waiters_are_not_stranded(
    db_session: Session,
    project: Project,
) -> None:
    """The sweep is the only thing that ends a run whose worker was killed.

    An agent parked on that run is woken by the terminal event. If the
    sweep flips the status silently, the ordinary case of a restarted
    worker becomes a multi-hour hang that ends only at the wait deadline.
    """

    from backend.models.events.domain_events import DomainEvent
    from backend.modules.ontology.identity_resolution.runs.run_events import (
        RESOLUTION_RUN_CANCELLED_EVENT,
    )

    run = _queued_run(db_session, project)
    assert claim_resolution_run(db_session, run_id=run.id, lease_token=uuid.uuid4()) is not None
    lease = db_session.get(EntityResolutionRunLease, run.id)
    assert lease is not None
    lease.expires_at = utcnow() - timedelta(seconds=1)
    run.status = RESOLUTION_RUN_CANCELLING
    db_session.add(lease)
    db_session.add(run)
    db_session.commit()

    assert _finalize_stale_cancelling_runs(db_session) == 1

    events = db_session.exec(
        select(DomainEvent).where(DomainEvent.verb == RESOLUTION_RUN_CANCELLED_EVENT)
    ).all()
    matching = [e for e in events if str((e.payload or {}).get("run_id")) == str(run.id)]
    assert len(matching) == 1, "a reaped run must publish exactly one terminal event"
    assert matching[0].payload["status"] == RESOLUTION_RUN_CANCELLED
