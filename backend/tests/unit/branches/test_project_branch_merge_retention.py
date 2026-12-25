"""Retained merge recovery and explicit retirement preserve terminal state."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch, ProjectBranchMergeRun
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.project_branches.lifecycle import restore_project_branch
from backend.modules.project_branches.merge import execute_branch_run


def test_merged_run_retry_returns_its_report_without_merging_again(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Durable merge report",
        status="merging",
        merged_at=utcnow(),
    )
    db_session.add(branch)
    db_session.flush()
    original = {
        "commit_id": str(uuid.uuid4()),
        "checks": {"ready": True},
        "promoted": {"datatable": 2},
        "retain_source": True,
    }
    run = ProjectBranchMergeRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        branch_id=branch.id,
        action="merge",
        report=original,
        lease_token=uuid.uuid4(),
    )
    db_session.add(run)
    db_session.flush()
    monkeypatch.setattr(
        "backend.modules.project_branches.merge.execute_layered_merge",
        lambda *_args, **_kwargs: pytest.fail("a merged run merged again"),
    )
    assert execute_branch_run(db_session, run=run) == original


@pytest.mark.parametrize("merged", [False, True])
def test_delete_skips_readiness_and_restore_preserves_merged_status(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    merged: bool,
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Recoverable retirement",
        merged_at=utcnow() if merged else None,
    )
    db_session.add(branch)
    db_session.flush()
    with project_branch_scope(branch.id):
        retained = DataTable(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            display_name="Retained source",
            pg_table_name=f"retained_{uuid.uuid4().hex}",
            columns=[],
        )
        db_session.add(retained)
        db_session.flush()
    # The delete run holds the branch from here.
    branch.status = "deleting"
    db_session.add(branch)
    db_session.flush()
    run = ProjectBranchMergeRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        branch_id=branch.id,
        action="delete",
        lease_token=uuid.uuid4(),
    )
    db_session.add(run)
    db_session.flush()
    monkeypatch.setattr(
        "backend.modules.project_branches.merge.branch_checks_with_conflicts",
        lambda *_args, **_kwargs: pytest.fail("delete attempted merge readiness"),
    )
    report = execute_branch_run(db_session, run=run)
    assert report["recoverable"] is True
    assert branch.status == "deleted"
    assert branch.archived_at is not None
    restored = restore_project_branch(db_session, branch=branch, actor_id=None)
    assert restored.status == ("merged" if merged else "active")
    assert restored.archived_at is None
    with project_branch_scope(branch.id):
        assert (
            db_session.exec(select(DataTable).where(DataTable.id == retained.id))
            .one()
            .project_branch_id
            == branch.id
        )


@pytest.mark.parametrize("action", ["stage", "unstage", "commit"])
def test_preparation_dispatch_skips_merge_checks_and_cleanup(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Preparation dispatch",
        status="merging",
    )
    db_session.add(branch)
    db_session.flush()
    run = ProjectBranchMergeRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        branch_id=branch.id,
        action=action,
        lease_token=uuid.uuid4(),
    )
    expected = {"action": action, "preparation_completed": True}

    def prepare(session, **kwargs):
        assert session is db_session
        assert kwargs["branch"] is branch
        assert kwargs["run"] is run
        assert callable(kwargs["commit_fence"])
        return expected

    monkeypatch.setattr("backend.modules.project_branches.merge.prepare_branch", prepare)
    for function in ("branch_checks_with_conflicts", "execute_layered_merge"):
        monkeypatch.setattr(
            f"backend.modules.project_branches.merge.{function}",
            lambda *_args, **_kwargs: pytest.fail("preparation entered merge path"),
        )
    assert execute_branch_run(db_session, run=run) == expected
