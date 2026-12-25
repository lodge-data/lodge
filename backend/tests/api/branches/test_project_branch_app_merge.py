from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.access.users import User
from backend.models.assets.provenance_operations import ProvenanceOperation
from backend.models.assets.versions import AssetVersion
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.models.workspaces.app import AppWorkspace
from backend.modules.app_workspaces.service import create_app_workspace, update_app_workspace
from backend.modules.project_branches.branch_runs import enqueue_branch_run
from backend.modules.project_branches.branches import commit_staged_changes, stage_changes
from backend.modules.project_branches.merge import (
    claim_branch_run,
    complete_branch_run,
    execute_branch_run,
)

pytestmark = pytest.mark.integration


def test_branch_merge_binds_provenance_before_updating_main_app(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    main = create_app_workspace(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=admin_user.id,
        name="Rankings",
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"app-merge-{uuid.uuid4()}",
        created_by=admin_user.id,
    )
    db_session.add(branch)
    db_session.commit()
    main_id = main.id

    main_source = dict(main.source_files)
    main_source["src/App.tsx"] = "export default function App(){return <main>Main</main>}\n"
    main = update_app_workspace(
        db_session,
        workspace=main,
        actor_id=admin_user.id,
        expected_revision=main.revision,
        source_files=main_source,
        tool_name="pytest.main_app_update",
    )
    db_session.commit()

    with project_branch_scope(branch.id):
        visible = db_session.get(AppWorkspace, main_id)
        assert visible is not None
        source = dict(visible.source_files)
        source["src/App.tsx"] = "export default function App(){return <main>Ranked</main>}\n"
        working = update_app_workspace(
            db_session,
            workspace=visible,
            actor_id=admin_user.id,
            expected_revision=visible.revision,
            source_files=source,
            tool_name="pytest.branch_app_merge",
        )
        db_session.commit()
        assert working.id != main_id

        change = db_session.exec(
            select(ProjectBranchChange).where(
                ProjectBranchChange.branch_id == branch.id,
                ProjectBranchChange.resource_kind == "app_workspace",
            )
        ).one()
        stage_changes(
            db_session,
            branch=branch,
            changes=[change],
            staged=True,
            actor_id=admin_user.id,
        )
        commit_staged_changes(
            db_session,
            branch=branch,
            actor_id=admin_user.id,
            message="fix(app): update rankings",
        )
        run = enqueue_branch_run(
            db_session,
            branch=branch,
            action="merge",
            actor_id=admin_user.id,
        )
        db_session.commit()

        claimed = claim_branch_run(db_session, run_id=run.id)
        assert claimed is not None and claimed.lease_token is not None
        report = execute_branch_run(db_session, run=claimed)
        complete_branch_run(
            db_session,
            run=claimed,
            lease_token=claimed.lease_token,
            report=report,
        )

    merged = db_session.exec(
        select(AppWorkspace)
        .where(AppWorkspace.id == main_id, col(AppWorkspace.project_branch_id).is_(None))
        .execution_options(include_all_project_branches=True)
    ).one()
    assert merged.source_files["src/App.tsx"] == source["src/App.tsx"]
    versions = list(
        db_session.exec(
            select(AssetVersion)
            .where(
                AssetVersion.asset_kind == "app_workspace",
                AssetVersion.asset_id == main_id,
                col(AssetVersion.project_branch_id).is_(None),
            )
            .order_by(col(AssetVersion.version_number))
        ).all()
    )
    assert [version.version_number for version in versions] == [1, 2]
    assert versions[1].snapshot["source_files"]["src/App.tsx"] == main_source["src/App.tsx"]
    operations = list(
        db_session.exec(
            select(ProvenanceOperation).where(
                ProvenanceOperation.asset_kind == "app_workspace",
                ProvenanceOperation.asset_id == main_id,
                ProvenanceOperation.operation_type == "branch_merge",
                col(ProvenanceOperation.project_branch_id).is_(None),
            )
        ).all()
    )
    assert len(operations) == 1
    assert operations[0].metadata_json["branch_commit_id"] == report["commit_id"]
