"""Race coverage for irreversible branch-delete storage calls."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.ops.tasks.system.project_branch_release import (
    run_scheduled_project_branch_release,
)
from backend.core.runtime import (
    FAILURE_DEADLINE_EXCEEDED,
    RunLeaseLost,
    force_fail_run,
    report_progress,
)
from backend.models.assets.materializations import AssetMaterialization
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.project_branches import purge as branch_purge
from backend.modules.project_branches.branches import enqueue_branch_run
from backend.modules.project_branches.merge import claim_branch_run
from backend.tests.unit.branches.test_project_branch_run_lifecycle import KIND
from backend.tests.unit.branches.test_project_branch_run_lifecycle import branch as branch

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("revocation_point", ["blob", "table"])
def test_revocation_stops_after_external_delete_and_quarantines_branch(
    db_session: Session,
    session_factory: Any,
    project: Project,
    branch: ProjectBranch,
    monkeypatch: pytest.MonkeyPatch,
    revocation_point: str,
) -> None:
    """The post-call fence aborts a zombie before its next mutation."""

    materialization = AssetMaterialization(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=branch.id,
        asset_kind="datatable",
        asset_id=uuid.uuid4(),
    )
    with project_branch_scope(branch.id):
        db_session.add(materialization)
        if revocation_point == "table":
            db_session.add(
                DataTable(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    project_branch_id=branch.id,
                    display_name="Quarantined delete table",
                    pg_table_name=f"data_quarantine_{uuid.uuid4().hex}",
                )
            )
        db_session.commit()

    with project_branch_scope(branch.id):
        run = enqueue_branch_run(
            db_session, branch=branch, action="delete", actor_id=None, confirm_committed=True
        )
        db_session.commit()
    with project_branch_scope(branch.id):
        claimed = claim_branch_run(db_session, run_id=run.id)
    assert claimed is not None
    token = claimed.lease_token
    assert token is not None

    def publish(stage: str, completed: int, total: int, records: int) -> None:
        report_progress(
            KIND,
            run.id,
            lease_token=token,
            done=records,
            stage=stage,
            values={"progress": {"completed": completed, "total": total}},
            session_factory=session_factory,
        )

    def revoke() -> None:
        assert force_fail_run(
            db_session,
            KIND,
            run.id,
            error="recovery revoked the external delete worker",
            failure_kind=FAILURE_DEADLINE_EXCEEDED,
        )
        db_session.commit()

    def external_blob_delete(_keys: Any) -> int:
        if revocation_point == "blob":
            revoke()
        return 0

    def external_table_delete(_session: Session, _datatable: DataTable) -> None:
        if revocation_point == "table":
            revoke()

    monkeypatch.setattr(branch_purge, "purge_blob_keys_strict", external_blob_delete)
    monkeypatch.setattr(branch_purge, "_drop_datatable_relation", external_table_delete)

    with project_branch_scope(branch.id):
        with pytest.raises(RunLeaseLost):
            branch_purge.purge_branch_state(
                db_session,
                branch_id=branch.id,
                publish_progress=publish,
                checkpoint=lambda: None,
            )
        db_session.rollback()
        assert db_session.get(AssetMaterialization, materialization.id) is not None

    assert run_scheduled_project_branch_release(db_session) == 0
    db_session.refresh(branch)
    assert branch.status == "deleting"

    with project_branch_scope(branch.id):
        retry = enqueue_branch_run(
            db_session, branch=branch, action="delete", actor_id=None, confirm_committed=True
        )
        db_session.commit()
    assert retry.report == {
        "quarantine_retry": True,
        "previous_branch_status": "deleting",
    }
