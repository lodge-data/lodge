"""Fault injection for entity-resolution rollout interruption and recovery."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlmodel import Session

from backend.api.admin_entity.resolution_run_reads import run_to_read
from backend.core.ops.tasks.system.entity_resolution_recovery import (
    run_scheduled_entity_resolution_recovery,
)
from backend.models.base import utcnow
from backend.models.knowledge.entity_resolution_checkpoints import EntityResolutionRunLease
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_CANCELLED,
    RESOLUTION_RUN_COMPLETED,
    RESOLUTION_RUN_FAILED,
    RESOLUTION_RUN_QUEUED,
    RESOLUTION_RUN_RUNNING,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.runs.run_leases import (
    ResolutionRunLeaseLost,
    assert_resolution_run_lease,
    claim_resolution_run,
    handoff_interrupted_resolution_run,
    reserve_resolution_run_recovery,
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


@pytest.mark.parametrize(
    "progress",
    [{}, {"stage": "blocking", "stage_index": 3, "stage_total": 7}],
)
def test_interrupted_owner_hands_off_before_or_after_durable_progress(
    db_session: Session,
    project: Project,
    progress: dict[str, object],
) -> None:
    run = _queued_run(db_session, project)
    token = uuid.uuid4()
    assert claim_resolution_run(db_session, run_id=run.id, lease_token=token) is not None
    run.status = RESOLUTION_RUN_RUNNING
    run.progress = progress
    db_session.add(run)
    db_session.commit()

    handoff_interrupted_resolution_run(db_session, run_id=run.id, lease_token=token)
    db_session.commit()

    db_session.refresh(run)
    assert run.status == RESOLUTION_RUN_QUEUED
    assert run.progress.get("stage") == progress.get("stage")
    assert run.progress["detail"]["execution_state"] == "recovering"
    assert db_session.get(EntityResolutionRunLease, run.id) is None
    with pytest.raises(ResolutionRunLeaseLost):
        assert_resolution_run_lease(db_session, run_id=run.id, lease_token=token)


@pytest.mark.parametrize("terminal_status", [RESOLUTION_RUN_COMPLETED, RESOLUTION_RUN_CANCELLED])
def test_interrupted_stale_owner_cannot_resurrect_terminal_run(
    db_session: Session,
    project: Project,
    terminal_status: str,
) -> None:
    run = _queued_run(db_session, project)
    token = uuid.uuid4()
    assert claim_resolution_run(db_session, run_id=run.id, lease_token=token) is not None
    run.status = terminal_status
    db_session.add(run)
    db_session.commit()

    with pytest.raises(ResolutionRunLeaseLost):
        handoff_interrupted_resolution_run(db_session, run_id=run.id, lease_token=token)

    db_session.refresh(run)
    assert run.status == terminal_status


def test_recovery_reservation_deduplicates_ticks_and_matching_delivery_adopts_once(
    db_session: Session,
    project: Project,
) -> None:
    run = _queued_run(db_session, project)
    reservation = uuid.uuid4()

    assert reserve_resolution_run_recovery(
        db_session, run_id=run.id, reservation_token=reservation
    )
    for _ in range(4):
        assert not reserve_resolution_run_recovery(
            db_session, run_id=run.id, reservation_token=uuid.uuid4()
        )
    # Messages queued before the reservation protocol carry no token. A fence
    # release may deliver many of them; none may consume or replace the live
    # reservation.
    for _ in range(4):
        assert claim_resolution_run(
            db_session,
            run_id=run.id,
            lease_token=uuid.uuid4(),
            recovery_reservation_token=None,
        ) is None
    reserved_lease = db_session.get(EntityResolutionRunLease, run.id)
    assert reserved_lease is not None
    assert reserved_lease.lease_token == reservation

    execution_token = uuid.uuid4()
    assert claim_resolution_run(
        db_session,
        run_id=run.id,
        lease_token=execution_token,
        recovery_reservation_token=reservation,
    ) is not None
    assert claim_resolution_run(
        db_session,
        run_id=run.id,
        lease_token=uuid.uuid4(),
        recovery_reservation_token=reservation,
    ) is None
    lease = db_session.get(EntityResolutionRunLease, run.id)
    assert lease is not None
    assert lease.lease_token == execution_token


def test_expired_recovery_reservation_can_be_redispatched(
    db_session: Session,
    project: Project,
) -> None:
    run = _queued_run(db_session, project)
    assert reserve_resolution_run_recovery(
        db_session, run_id=run.id, reservation_token=uuid.uuid4()
    )
    lease = db_session.get(EntityResolutionRunLease, run.id)
    assert lease is not None
    lease.expires_at = utcnow() - timedelta(seconds=1)
    db_session.add(lease)
    db_session.commit()

    assert reserve_resolution_run_recovery(
        db_session, run_id=run.id, reservation_token=uuid.uuid4()
    )
    db_session.refresh(run)
    assert run.progress["detail"]["recovery_dispatch_count"] == 2


def test_recovery_scheduler_reserves_only_one_delivery_across_ticks(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _queued_run(db_session, project)
    deliveries: list[dict[str, object]] = []
    monkeypatch.setattr(
        "backend.core.project_branches.runtime.active_project_branch_scopes",
        lambda _session: [None],
    )
    monkeypatch.setattr(
        "backend.workers.entity_resolution.enqueue_entity_resolution_run",
        lambda **kwargs: deliveries.append(kwargs),
    )

    assert run_scheduled_entity_resolution_recovery(db_session) == 1
    for _ in range(4):
        assert run_scheduled_entity_resolution_recovery(db_session) == 0

    assert len(deliveries) == 1
    assert deliveries[0]["run_id"] == run.id
    assert deliveries[0]["recovery_reservation_token"] is not None
    db_session.refresh(run)
    read = run_to_read(run)
    assert read.status == RESOLUTION_RUN_QUEUED
    assert read.execution_state == "recovering"


def _interrupt_after_running(session: Session, *, run_id: uuid.UUID) -> None:
    from dramatiq.middleware import Shutdown

    owned = session.get(EntityResolutionRun, run_id)
    assert owned is not None
    owned.status = RESOLUTION_RUN_RUNNING
    session.add(owned)
    session.commit()
    raise Shutdown()


def test_actor_interrupt_hands_owned_run_back_to_queue(
    db_session: Session,
    session_factory,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dramatiq.middleware import Shutdown

    import backend.workers.runtime as runtime
    from backend.modules.ontology.identity_resolution.runs import run_dispatch
    from backend.workers.entity_resolution import run_entity_resolution_actor

    run = _queued_run(db_session, project)
    child = EntityResolutionRun(
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        contract_id=run.contract_id,
        contract_version=run.contract_version,
        entity_type_name=run.entity_type_name,
        status=RESOLUTION_RUN_RUNNING,
        metadata_json={"resolution_cycle": {"cycle_run_id": str(run.id)}},
    )
    db_session.add(child)
    db_session.commit()
    monkeypatch.setattr(runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(runtime, "get_session", session_factory)
    monkeypatch.setattr(
        run_dispatch,
        "execute_queued_resolution_run",
        lambda session, **_kwargs: _interrupt_after_running(session, run_id=run.id),
    )

    with pytest.raises(Shutdown):
        run_entity_resolution_actor.fn(str(run.id))

    db_session.expire_all()
    recovered = db_session.get(EntityResolutionRun, run.id)
    assert recovered is not None
    assert recovered.status == RESOLUTION_RUN_QUEUED
    assert recovered.progress["detail"]["execution_state"] == "recovering"
    assert db_session.get(EntityResolutionRunLease, run.id) is None
    persisted_child = db_session.get(EntityResolutionRun, child.id)
    assert persisted_child is not None
    assert persisted_child.status == RESOLUTION_RUN_FAILED
    assert run_to_read(persisted_child).execution_state == "interrupted"


def test_actor_requests_graceful_shutdown_notification() -> None:
    from backend.workers.entity_resolution import run_entity_resolution_actor

    assert run_entity_resolution_actor.options["notify_shutdown"] is True


def test_reserved_actor_delivery_adopts_once_and_duplicate_creates_no_child(
    db_session: Session,
    session_factory,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.workers.runtime as runtime
    from backend.modules.ontology.identity_resolution.runs import run_dispatch
    from backend.workers.entity_resolution import run_entity_resolution_actor

    run = _queued_run(db_session, project)
    abandoned_child = EntityResolutionRun(
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        contract_id=run.contract_id,
        contract_version=run.contract_version,
        entity_type_name=run.entity_type_name,
        status=RESOLUTION_RUN_RUNNING,
        metadata_json={"resolution_cycle": {"cycle_run_id": str(run.id)}},
    )
    db_session.add(abandoned_child)
    db_session.commit()
    reservation = uuid.uuid4()
    assert reserve_resolution_run_recovery(
        db_session,
        run_id=run.id,
        reservation_token=reservation,
    )
    executions: list[uuid.UUID] = []

    def complete_replacement(session: Session, **_kwargs: object) -> None:
        root = session.get(EntityResolutionRun, run.id)
        assert root is not None
        replacement = EntityResolutionRun(
            tenant_id=root.tenant_id,
            project_id=root.project_id,
            contract_id=root.contract_id,
            contract_version=root.contract_version,
            entity_type_name=root.entity_type_name,
            status=RESOLUTION_RUN_COMPLETED,
            metadata_json={"resolution_cycle": {"cycle_run_id": str(root.id)}},
        )
        root.status = RESOLUTION_RUN_COMPLETED
        executions.append(replacement.id)
        session.add_all([root, replacement])
        session.commit()

    monkeypatch.setattr(runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(runtime, "get_session", session_factory)
    monkeypatch.setattr(run_dispatch, "execute_queued_resolution_run", complete_replacement)

    payload = (str(run.id), None, str(reservation))
    run_entity_resolution_actor.fn(*payload)
    run_entity_resolution_actor.fn(*payload)

    assert len(executions) == 1
    db_session.refresh(abandoned_child)
    assert abandoned_child.status == RESOLUTION_RUN_FAILED
    replacement = db_session.get(EntityResolutionRun, executions[0])
    assert replacement is not None
    assert replacement.status == RESOLUTION_RUN_COMPLETED


def test_actor_interruption_callback_failure_keeps_expiry_recovery_available(
    db_session: Session,
    session_factory,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dramatiq.middleware import Shutdown

    import backend.workers.runtime as runtime
    from backend.modules.ontology.identity_resolution.runs import run_dispatch, run_leases
    from backend.workers.entity_resolution import run_entity_resolution_actor

    run = _queued_run(db_session, project)
    monkeypatch.setattr(runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(runtime, "get_session", session_factory)
    monkeypatch.setattr(
        run_dispatch,
        "execute_queued_resolution_run",
        lambda session, **_kwargs: _interrupt_after_running(session, run_id=run.id),
    )

    def fail_handoff(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(run_leases, "handoff_interrupted_resolution_run", fail_handoff)

    with pytest.raises(Shutdown):
        run_entity_resolution_actor.fn(str(run.id))

    db_session.expire_all()
    stuck = db_session.get(EntityResolutionRun, run.id)
    assert stuck is not None
    assert stuck.status == RESOLUTION_RUN_RUNNING
    assert stuck.id in stale_resolution_run_ids(db_session)
