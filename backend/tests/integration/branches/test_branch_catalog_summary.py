"""Integration tests for batched branch collaboration summaries."""

from __future__ import annotations

import uuid
from unittest.mock import patch

from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.access.users import User
from backend.models.communications.agent_goals import ConversationAgentGoal
from backend.models.communications.conversations import Conversation
from backend.models.project_branches import ProjectBranchCommit, ProjectBranchMergeRun
from backend.models.projects.projects import Project
from backend.models.workspaces.app import AppWorkspace
from backend.modules.project_branches.branch_catalog_summary import summarize_project_branches
from backend.modules.project_branches.branches import record_branch_change
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.modules.project_branches.service import create_project_branch


def test_branch_catalog_summary_reports_authors_counts_live_work_and_collisions(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    admin_user.display_name = "Selma"
    db_session.add(admin_user)

    shared_app = AppWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Internal Ops App",
        created_by=admin_user.id,
    )
    other_app = AppWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Separate App",
        created_by=admin_user.id,
    )
    db_session.add(shared_app)
    db_session.add(other_app)
    db_session.flush()

    branch_a = create_project_branch(
        db_session, project=project, name="Touchpoints", actor_id=admin_user.id
    )
    branch_b = create_project_branch(
        db_session, project=project, name="Ops Refresh", actor_id=admin_user.id
    )
    branch_c = create_project_branch(
        db_session, project=project, name="Disjoint Work", actor_id=admin_user.id
    )
    db_session.flush()

    # Branch A forks the shared app + adds a relationship type + adds an entity.
    with project_branch_scope(branch_a.id):
        copy_a = ensure_working_copy(
            db_session,
            shared_app,
            resource_kind="app_workspace",
            display_name=shared_app.name,
        )
        copy_a.description = "Touchpoints update"
        db_session.add(copy_a)
        record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="relationship_type",
            resource_id=uuid.uuid4(),
            display_name="touchpoint_link",
            change_type="created",
            row_fingerprint="fp-a2",
        )
        record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="entity",
            resource_id=uuid.uuid4(),
            display_name="Scratch Record",
            change_type="created",
            row_fingerprint="fp-a3",
        )
        db_session.flush()

    # Branch B also forks the same shared app (collision!) and has an active agent goal + commit.
    with project_branch_scope(branch_b.id):
        copy_b = ensure_working_copy(
            db_session,
            shared_app,
            resource_kind="app_workspace",
            display_name=shared_app.name,
        )
        copy_b.description = "Ops refresh"
        db_session.add(copy_b)
        convo = Conversation(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch_b.id,
            user_id=admin_user.id,
            title="Branch work",
        )
        db_session.add(convo)
        db_session.flush()
        db_session.add(
            ConversationAgentGoal(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch_b.id,
                conversation_id=convo.id,
                user_id=admin_user.id,
                objective="Polish layout",
                status="active",
            )
        )
        db_session.flush()
    db_session.add(
        ProjectBranchCommit(
            tenant_id=project.tenant_id,
            project_id=project.id,
            branch_id=branch_b.id,
            message="Checkpoint",
            tree_fingerprint="tree-1",
            seq=1,
            created_by=admin_user.id,
        )
    )
    db_session.add(
        ProjectBranchMergeRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            branch_id=branch_a.id,
            action="rebase",
            status="running",
            stage="rebasing",
        )
    )
    db_session.flush()

    # Branch C forks a completely different app.
    with project_branch_scope(branch_c.id):
        copy_c = ensure_working_copy(
            db_session,
            other_app,
            resource_kind="app_workspace",
            display_name=other_app.name,
        )
        copy_c.description = "Separate update"
        db_session.add(copy_c)
        db_session.flush()
    db_session.commit()

    summaries = summarize_project_branches(
        db_session,
        project_id=project.id,
        branches=[branch_a, branch_b, branch_c],
    )

    a = summaries[branch_a.id]
    assert a["created_by"] == admin_user.id
    assert a["created_by_name"] == "Selma"
    assert a["total_changes"] == 3
    assert a["uncommitted_changes"] == 3
    assert a["change_counts"] == {"app_workspace": 1, "relationship_type": 1, "entity": 1}
    assert a["active_run_action"] == "rebase"
    assert a["active_agent_count"] == 0
    # Raw entity is counted in change_counts, not listed in touched_resources.
    assert {item["resource_kind"] for item in a["touched_resources"]} == {
        "app_workspace",
        "relationship_type",
    }
    assert a["overlapping_branch_names"] == ["Ops Refresh"]

    b = summaries[branch_b.id]
    assert b["commit_count"] == 1
    assert b["active_agent_count"] == 1
    assert b["overlapping_branch_names"] == ["Touchpoints"]

    c = summaries[branch_c.id]
    assert c["overlapping_branch_names"] == []


def test_branch_catalog_summary_withholds_inaccessible_resources_and_collisions(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    secret_app = AppWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Private App",
        created_by=admin_user.id,
    )
    db_session.add(secret_app)
    db_session.flush()

    branch_a = create_project_branch(
        db_session, project=project, name="Branch A", actor_id=admin_user.id
    )
    branch_b = create_project_branch(
        db_session, project=project, name="Branch B", actor_id=admin_user.id
    )
    db_session.flush()

    for branch in (branch_a, branch_b):
        with project_branch_scope(branch.id):
            copy = ensure_working_copy(
                db_session,
                secret_app,
                resource_kind="app_workspace",
                display_name=secret_app.name,
            )
            copy.description = f"edit on {branch.name}"
            db_session.add(copy)
            db_session.flush()
    db_session.commit()

    # Simulate a restricted caller for whom ChangeAccess hides the private app rows.
    with patch(
        "backend.modules.project_branches.branch_catalog_summary.ChangeAccess.visible",
        side_effect=lambda rows: ([], len(rows)),
    ):
        summaries = summarize_project_branches(
            db_session,
            project_id=project.id,
            branches=[branch_a, branch_b],
        )

    assert summaries[branch_a.id]["touched_resources"] == []
    assert summaries[branch_a.id]["overlapping_branch_names"] == []
    assert summaries[branch_b.id]["touched_resources"] == []
    assert summaries[branch_b.id]["overlapping_branch_names"] == []
