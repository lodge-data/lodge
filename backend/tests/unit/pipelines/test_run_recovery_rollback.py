"""Recovery publishes only actions whose scope transaction committed."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id, project_branch_scope
from backend.core.runtime import recovery
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch
from backend.tests.unit.misc.run_lifecycle_helpers import ago, make_probe_run, probe_run_kind

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("failure_point", ["row", "commit"])
def test_rolled_back_scope_neither_dispatches_nor_reports_actions(
    db_session: Session, dispatches, monkeypatch: pytest.MonkeyPatch, failure_point: str
) -> None:
    kind = probe_run_kind()
    queued = make_probe_run(db_session, subject="queued", created_at=ago(minutes=40))
    expired = make_probe_run(
        db_session, subject="expired", created_at=ago(minutes=35), deadline_at=ago(minutes=30)
    )
    last = make_probe_run(db_session, subject="last", created_at=ago(minutes=30))
    queued_id, last_id = queued.id, last.id
    recover_row = recovery._recover_row
    commit = db_session.commit
    commits = 0

    def fail_row(session, run_kind, run, now, outcome):
        if run.id == last_id:
            raise RuntimeError("injected later-row failure")
        return recover_row(session, run_kind, run, now, outcome)

    def fail_commit():
        nonlocal commits
        commits += 1
        if commits == 2:  # Scope discovery commits first, scope writes second.
            raise RuntimeError("injected scope commit failure")
        return commit()

    with monkeypatch.context() as patch:
        if failure_point == "row":
            patch.setattr(recovery, "_recover_row", fail_row)
        else:
            patch.setattr(db_session, "commit", fail_commit)
        outcome = recovery.sweep_run_kind(db_session, kind)

    assert outcome.scope_failures == 1
    assert dispatches == []
    assert outcome.actions == 0
    assert outcome.deadline_failures == 0
    for run in (queued, expired, last):
        db_session.refresh(run)
        assert run.status == "queued"
        assert run.dispatch_count == 0
        assert run.dispatch_expires_at is None

    retried = recovery.sweep_run_kind(db_session, kind)
    assert retried.scope_failures == 0
    assert retried.dispatched == 2
    assert retried.deadline_failures == 1
    assert {item["run_id"] for item in dispatches} == {queued_id, last_id}
    db_session.refresh(expired)
    assert expired.status == "failed"


@pytest.mark.parametrize("failed_scope", [1, 2])
def test_scope_failure_preserves_other_scopes_committed_actions(
    db_session: Session, project, dispatches, monkeypatch: pytest.MonkeyPatch, failed_scope: int
) -> None:
    kind = probe_run_kind()
    queued_ids = {}
    for index in (1, 2):
        branch = ProjectBranch(
            id=uuid.UUID(int=index),
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=f"recovery-scope-{index}",
            clock_at=utcnow(),
        )
        db_session.add(branch)
        db_session.commit()
        with project_branch_scope(branch.id):
            queued = make_probe_run(
                db_session,
                subject=f"queued-{index}",
                project_branch_id=branch.id,
                created_at=ago(minutes=40),
            )
            queued_ids[index] = queued.id
            make_probe_run(
                db_session,
                subject=f"expired-{index}",
                project_branch_id=branch.id,
                created_at=ago(minutes=35),
                deadline_at=ago(minutes=30),
            )

    commit = db_session.commit

    def fail_scope_commit():
        if current_project_branch_id() == uuid.UUID(int=failed_scope):
            raise RuntimeError("injected branch commit failure")
        return commit()

    with monkeypatch.context() as patch:
        patch.setattr(db_session, "commit", fail_scope_commit)
        outcome = recovery.sweep_run_kind(db_session, kind)

    successful_scope = 3 - failed_scope
    assert outcome.scope_failures == 1
    assert outcome.deadline_failures == 1
    assert outcome.dispatched == 1
    assert dispatches == [
        {
            "run_id": queued_ids[successful_scope],
            "project_branch_id": uuid.UUID(int=successful_scope),
        }
    ]
    retried = recovery.sweep_run_kind(db_session, kind)
    assert retried.scope_failures == 0
    assert retried.deadline_failures == 1
    assert retried.dispatched == 1
    assert dispatches[-1] == {
        "run_id": queued_ids[failed_scope],
        "project_branch_id": uuid.UUID(int=failed_scope),
    }
