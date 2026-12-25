"""Terminal-state recovery for inline resolution-cycle pass runs."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy.engine import Engine
from sqlmodel import Session, col, select

from backend.api.admin_entity.resolution_run_reads import run_to_read
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ops.tasks.system.entity_resolution_recovery import (
    run_scheduled_entity_resolution_recovery,
)
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.entity_resolution_checkpoints import (
    EntityResolutionCheckpoint,
    EntityResolutionRunLease,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_CANCELLED,
    RESOLUTION_RUN_COMPLETED,
    RESOLUTION_RUN_FAILED,
    RESOLUTION_RUN_QUEUED,
    RESOLUTION_RUN_RUNNING,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.runs.cycle_child_lifecycle import (
    interrupt_active_cycle_children,
)
from backend.modules.ontology.identity_resolution.runs.execution_fence import (
    assert_checkpoint_lease_or_rollback,
)
from backend.modules.ontology.identity_resolution.runs.run_failures import (
    persist_cancelled_resolution_run,
    persist_failed_resolution_run,
)
from backend.modules.ontology.identity_resolution.runs.run_leases import (
    ResolutionRunLeaseLost,
    assert_resolution_run_lease,
    claim_resolution_run,
    reserve_resolution_run_recovery,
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


def _running_child(root: EntityResolutionRun) -> EntityResolutionRun:
    return EntityResolutionRun(
        tenant_id=root.tenant_id,
        project_id=root.project_id,
        project_branch_id=root.project_branch_id,
        contract_id=root.contract_id,
        contract_version=root.contract_version,
        entity_type_name=root.entity_type_name,
        status=RESOLUTION_RUN_RUNNING,
        metadata_json={"resolution_cycle": {"cycle_run_id": str(root.id)}},
    )


def test_root_failure_terminalizes_active_cycle_children(
    db_session: Session,
    project: Project,
) -> None:
    root = _queued_run(db_session, project)
    root.status = RESOLUTION_RUN_RUNNING
    child = _running_child(root)
    db_session.add_all([root, child])
    db_session.commit()

    persist_failed_resolution_run(db_session, run=root, error=RuntimeError("judge failed"))

    db_session.refresh(root)
    db_session.refresh(child)
    assert root.status == RESOLUTION_RUN_FAILED
    assert child.status == RESOLUTION_RUN_FAILED
    assert child.completed_at is not None


def test_recovery_reservation_fences_abandoned_child_and_keeps_root_checkpoint(
    db_session: Session,
    project: Project,
) -> None:
    root = _queued_run(db_session, project)
    old_token = uuid.uuid4()
    assert claim_resolution_run(db_session, run_id=root.id, lease_token=old_token) is not None
    root.status = RESOLUTION_RUN_RUNNING
    child = _running_child(root)
    checkpoint = EntityResolutionCheckpoint(
        tenant_id=root.tenant_id,
        project_id=root.project_id,
        project_branch_id=root.project_branch_id,
        producer_run_id=root.id,
        checkpoint_kind="identifier_claim_backfill",
        input_digest="a" * 64,
        artifact_key="resolution/test/checkpoint.parquet",
        artifact_sha256="b" * 64,
        row_count=17,
        completed_at=utcnow(),
    )
    db_session.add_all([root, child, checkpoint])
    lease = db_session.get(EntityResolutionRunLease, root.id)
    assert lease is not None
    lease.expires_at = utcnow() - timedelta(seconds=1)
    db_session.add(lease)
    db_session.commit()

    reservation = uuid.uuid4()
    assert reserve_resolution_run_recovery(
        db_session,
        run_id=root.id,
        reservation_token=reservation,
    )

    db_session.refresh(child)
    assert child.status == RESOLUTION_RUN_FAILED
    assert child.completed_at is not None
    assert run_to_read(child).execution_state == "interrupted"
    assert child.progress["detail"]["recovery_reason"] == "stale_root_reserved"
    assert db_session.get(EntityResolutionCheckpoint, checkpoint.id) is not None
    with pytest.raises(ResolutionRunLeaseLost):
        assert_resolution_run_lease(db_session, run_id=root.id, lease_token=old_token)

    execution_token = uuid.uuid4()
    assert claim_resolution_run(
        db_session,
        run_id=root.id,
        lease_token=execution_token,
        recovery_reservation_token=reservation,
    ) is not None
    assert claim_resolution_run(
        db_session,
        run_id=root.id,
        lease_token=uuid.uuid4(),
        recovery_reservation_token=reservation,
    ) is None
    replacement = _running_child(root)
    db_session.add(replacement)
    db_session.commit()
    assert replacement.id != child.id
    assert db_session.get(EntityResolutionCheckpoint, checkpoint.id) is not None


def test_stale_owner_cannot_commit_child_completion_after_takeover(
    engine: Engine,
) -> None:
    owner_id = uuid.uuid4()
    project_id = uuid.uuid4()
    root_id: uuid.UUID | None = None
    child_id: uuid.UUID | None = None
    old_token = uuid.uuid4()
    try:
        with Session(engine) as setup:
            owner = User(
                id=owner_id,
                email=f"resolution-race-{owner_id}@test.local",
                display_name="Resolution race owner",
            )
            standalone_project = Project(
                id=project_id,
                tenant_id=None,
                name="Resolution stale-owner race",
                owner_id=owner_id,
            )
            setup.add_all([owner, standalone_project])
            setup.commit()
            root = _queued_run(setup, standalone_project)
            root_id = root.id
            assert claim_resolution_run(setup, run_id=root.id, lease_token=old_token) is not None
            root.status = RESOLUTION_RUN_RUNNING
            child = _running_child(root)
            child_id = child.id
            setup.add_all([root, child])
            lease = setup.get(EntityResolutionRunLease, root.id)
            assert lease is not None
            lease.expires_at = utcnow() - timedelta(seconds=1)
            setup.add(lease)
            setup.commit()

        with Session(engine) as old_owner, Session(engine) as recovery_owner:
            stale_child = old_owner.get(EntityResolutionRun, child_id)
            assert stale_child is not None
            stale_child.status = RESOLUTION_RUN_COMPLETED
            stale_child.completed_at = utcnow()
            old_owner.add(stale_child)

            assert reserve_resolution_run_recovery(
                recovery_owner,
                run_id=root_id,
                reservation_token=uuid.uuid4(),
            )

            class _OldOwnerCheckpoint:
                def assert_lease(self) -> None:
                    assert_resolution_run_lease(
                        old_owner,
                        run_id=root_id,
                        lease_token=old_token,
                    )

            with pytest.raises(ResolutionRunLeaseLost):
                assert_checkpoint_lease_or_rollback(
                    old_owner,
                    _OldOwnerCheckpoint(),
                )

        with Session(engine) as verifier:
            persisted_child = verifier.get(EntityResolutionRun, child_id)
            assert persisted_child is not None
            assert persisted_child.status == RESOLUTION_RUN_FAILED
            assert run_to_read(persisted_child).execution_state == "interrupted"
    finally:
        with Session(engine) as cleanup:
            run_ids = [run_id for run_id in (root_id, child_id) if run_id is not None]
            if run_ids:
                events = cleanup.exec(
                    select(DomainEvent).where(col(DomainEvent.asset_id).in_(run_ids))
                ).all()
                for event in events:
                    cleanup.delete(event)
            standalone_project = cleanup.get(Project, project_id)
            if standalone_project is not None:
                cleanup.delete(standalone_project)
            owner = cleanup.get(User, owner_id)
            if owner is not None:
                cleanup.delete(owner)
            cleanup.commit()


@pytest.mark.parametrize(
    ("root_status", "expected_child_status"),
    [
        (RESOLUTION_RUN_COMPLETED, RESOLUTION_RUN_FAILED),
        (RESOLUTION_RUN_FAILED, RESOLUTION_RUN_FAILED),
        (RESOLUTION_RUN_CANCELLED, RESOLUTION_RUN_CANCELLED),
    ],
)
def test_root_terminal_state_leaves_no_active_inline_child(
    db_session: Session,
    project: Project,
    root_status: str,
    expected_child_status: str,
) -> None:
    root = _queued_run(db_session, project)
    root.status = RESOLUTION_RUN_RUNNING
    child = _running_child(root)
    db_session.add_all([root, child])
    db_session.commit()

    if root_status == RESOLUTION_RUN_COMPLETED:
        root.status = RESOLUTION_RUN_COMPLETED
        root.completed_at = utcnow()
        interrupt_active_cycle_children(db_session, root_run=root, reason="root_completed")
        db_session.commit()
    elif root_status == RESOLUTION_RUN_FAILED:
        persist_failed_resolution_run(db_session, run=root, error=RuntimeError("failed"))
    else:
        persist_cancelled_resolution_run(db_session, run=root)

    db_session.refresh(root)
    db_session.refresh(child)
    assert root.status == root_status
    assert child.status == expected_child_status
    assert child.completed_at is not None


def test_child_cleanup_is_exactly_branch_and_tenant_scoped(
    db_session: Session,
    project: Project,
) -> None:
    root = _queued_run(db_session, project)
    root.status = RESOLUTION_RUN_RUNNING
    exact_child = _running_child(root)
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"recovery-scope-{uuid.uuid4()}",
    )
    db_session.add(branch)
    db_session.flush()
    wrong_branch = _running_child(root)
    wrong_branch.project_branch_id = branch.id
    wrong_tenant = _running_child(root)
    wrong_tenant.tenant_id = uuid.uuid4()
    db_session.info["explicit_branch_target"] = branch.id
    db_session.add_all([root, exact_child, wrong_branch, wrong_tenant])
    db_session.commit()
    db_session.info.pop("explicit_branch_target")

    assert interrupt_active_cycle_children(
        db_session,
        root_run=root,
        reason="stale_root_reserved",
    ) == 1
    db_session.commit()

    db_session.refresh(exact_child)
    db_session.refresh(wrong_tenant)
    assert exact_child.status == RESOLUTION_RUN_FAILED
    with selected_branch_scope(branch.id):
        persisted_wrong_branch = db_session.get(EntityResolutionRun, wrong_branch.id)
        assert persisted_wrong_branch is not None
        assert persisted_wrong_branch.status == RESOLUTION_RUN_RUNNING
    assert wrong_tenant.status == RESOLUTION_RUN_RUNNING


def test_recovery_terminalizes_child_of_terminal_root(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _queued_run(db_session, project)
    root.status = RESOLUTION_RUN_FAILED
    root.completed_at = utcnow()
    child = _running_child(root)
    db_session.add_all([root, child])
    db_session.commit()
    monkeypatch.setattr(
        "backend.workers.entity_resolution.enqueue_entity_resolution_run",
        lambda **_kwargs: None,
    )

    assert run_scheduled_entity_resolution_recovery(db_session) == 1

    db_session.refresh(child)
    assert child.status == RESOLUTION_RUN_FAILED
    assert child.completed_at is not None
