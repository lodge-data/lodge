"""A branch review never shows a reader more than the project's live rules allow.

Every project role can review a branch, so the review must judge each changed
record the way opening it would: a record the caller cannot read appears only
as a hidden count, never by name, id or details, and a merge report that names
records is withheld from a caller who cannot read all of them.
"""

from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.agent.project_branch_tool import ProjectBranchTool
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import project_branch_scope as branch_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchMergeRun,
)
from backend.models.projects.projects import Project
from backend.modules.permissions import add_member
from backend.modules.project_branches.branches import (
    commit_staged_changes,
    record_branch_change,
    set_change_staged,
)
from backend.tests.support.database_roles import system_scope
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_entity,
)

pytestmark = pytest.mark.integration

SECRET = "Secret Coach Ledger"
OPEN = "Open Coach Ledger"


def _branch_with_one_restricted_record(
    db_session: Session,
    project: Project,
    viewer: User,
    role: str = "viewer",
    *,
    commit: bool = True,
) -> tuple[ProjectBranch, uuid.UUID, uuid.UUID, object]:
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Slack trial")
    db_session.add(branch)
    db_session.flush()
    records = {}
    with branch_scope(branch.id):
        for name in (SECRET, OPEN):
            entity = Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                entity_type="person",
                canonical_name=name,
                aliases=[],
                properties={},
                source_locator={"url": f"https://example.test/{uuid.uuid4()}"},
            )
            db_session.add(entity)
            db_session.flush()
            record_branch_change(
                db_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                resource_kind="entity",
                resource_id=entity.id,
                display_name=name,
                details={"canonical_name": name},
            )
            records[name] = entity.id
        db_session.flush()
        for change in (
            []
            if not commit
            else db_session.exec(
                select(ProjectBranchChange).where(ProjectBranchChange.branch_id == branch.id)
            ).all()
        ):
            set_change_staged(
                db_session, branch=branch, change_id=change.id, staged=True, actor_id=None
            )
        if commit:
            commit_staged_changes(db_session, branch=branch, actor_id=None, message="Import staff")
    add_member(
        db_session,
        project_id=project.id,
        user_id=viewer.id,
        role=role,
        added_by=project.owner_id,
    )
    defined = define_dimension(db_session, project, "staff_only", ["executive"])
    restrict_entity(db_session, defined, records[SECRET], "executive")
    db_session.add(
        ProjectBranchMergeRun(
            project_id=project.id,
            tenant_id=project.tenant_id,
            branch_id=branch.id,
            action="merge",
            status="failed",
            report={"checks": [{"name": "conflicts", "detail": f"{SECRET} conflicts"}]},
            error=f"{SECRET} conflicts with Main",
        )
    )
    db_session.commit()
    return branch, records[SECRET], records[OPEN], defined


def test_viewer_sees_hidden_branch_changes_only_as_a_count(
    user_client: TestClient, db_session: Session, normal_user: User, project: Project
) -> None:
    branch, secret, open_record, _ = _branch_with_one_restricted_record(
        db_session, project, normal_user
    )

    review = user_client.get(f"/api/admin/pipelines/branches/{branch.id}/changes")

    assert review.status_code == 200, review.text
    body = review.json()
    assert [row["display_name"] for row in body["changes"]] == [OPEN]
    assert body["hidden_changes"] == 1
    assert SECRET not in review.text
    assert str(secret) not in review.text
    assert body["latest_run"]["report"] == {}
    assert body["latest_run"]["error"] is None
    assert body["latest_run"]["withheld"] is True
    assert str(open_record) in review.text


def test_viewer_search_and_commit_tree_do_not_reveal_hidden_records(
    user_client: TestClient, db_session: Session, normal_user: User, project: Project
) -> None:
    branch, secret, _, _ = _branch_with_one_restricted_record(db_session, project, normal_user)
    branch_commit = user_client.get(f"/api/admin/pipelines/branches/{branch.id}/commits")
    assert branch_commit.status_code == 200, branch_commit.text
    commit_id = branch_commit.json()[0]["id"]

    searched = user_client.get(
        f"/api/admin/pipelines/branches/{branch.id}/changes", params={"search": "Secret"}
    )
    tree = user_client.get(
        f"/api/admin/pipelines/branches/{branch.id}/changes", params={"commit_id": commit_id}
    )

    assert searched.status_code == 200, searched.text
    assert searched.json()["changes"] == []
    assert searched.json()["has_more"] is False
    # A hidden count under a name search would reveal that a hidden name matched.
    assert searched.json()["hidden_changes"] is None
    assert tree.status_code == 200, tree.text
    assert [row["display_name"] for row in tree.json()["changes"]] == [OPEN]
    assert tree.json()["hidden_changes"] == 1
    assert SECRET not in tree.text
    assert str(secret) not in tree.text


def test_viewer_cannot_read_a_merge_report_that_names_hidden_records(
    user_client: TestClient, db_session: Session, normal_user: User, project: Project
) -> None:
    branch, _, _, _ = _branch_with_one_restricted_record(db_session, project, normal_user)
    run = db_session.exec(
        select(ProjectBranchMergeRun).where(ProjectBranchMergeRun.branch_id == branch.id)
    ).one()

    response = user_client.get(f"/api/admin/pipelines/branch-runs/{run.id}")

    assert response.status_code == 200, response.text
    assert SECRET not in response.text
    assert response.json()["withheld"] is True
    assert response.json()["status"] == "failed"


def test_a_cleared_reader_sees_every_change_and_the_report(
    user_client: TestClient, db_session: Session, normal_user: User, project: Project
) -> None:
    branch, secret, _, defined = _branch_with_one_restricted_record(
        db_session, project, normal_user
    )
    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "executive")
    db_session.commit()

    review = user_client.get(f"/api/admin/pipelines/branches/{branch.id}/changes")

    assert review.status_code == 200, review.text
    body = review.json()
    assert sorted(row["display_name"] for row in body["changes"]) == sorted([OPEN, SECRET])
    assert body["hidden_changes"] == 0
    assert body["latest_run"]["withheld"] is False
    assert body["latest_run"]["error"] == f"{SECRET} conflicts with Main"
    assert str(secret) in review.text


def _change_ids(db_session: Session, branch: ProjectBranch) -> dict[str, uuid.UUID]:
    return {
        change.display_name: change.id
        for change in db_session.exec(
            select(ProjectBranchChange).where(ProjectBranchChange.branch_id == branch.id)
        ).all()
    }


def test_editor_cannot_touch_or_probe_a_hidden_change(
    user_client: TestClient, db_session: Session, normal_user: User, project: Project
) -> None:
    branch, _, _, _ = _branch_with_one_restricted_record(
        db_session, project, normal_user, role="editor", commit=False
    )
    ids = _change_ids(db_session, branch)
    base = f"/api/admin/pipelines/branches/{branch.id}/changes"

    patched = user_client.patch(f"{base}/{ids[SECRET]}", json={"staged": True})
    listed = user_client.post(
        f"{base}/stage", json={"staged": True, "change_ids": [str(ids[SECRET])]}
    )
    searched = user_client.post(
        f"{base}/stage", json={"staged": True, "all_matching": True, "search": "Coach"}
    )

    assert patched.status_code == 404, patched.text
    assert listed.status_code == 404, listed.text
    assert SECRET not in patched.text + listed.text + searched.text
    assert searched.status_code == 200, searched.text
    # Only the visible match is staged; the hidden one is neither touched nor counted.
    assert searched.json()["applied"] == 1
    staged = user_client.get(base, params={"state": "staged"}).json()
    assert [row["display_name"] for row in staged["changes"]] == [OPEN]
    assert staged["hidden_changes"] == 0
    untracked = user_client.get(base, params={"state": "untracked"}).json()
    assert untracked["changes"] == []
    assert untracked["hidden_changes"] == 1


def test_editor_can_stage_only_readable_relationships_on_the_reviewed_branch(
    user_client: TestClient, db_session: Session, normal_user: User, project: Project
) -> None:
    branch, secret, visible, _ = _branch_with_one_restricted_record(
        db_session, project, normal_user, role="editor", commit=False
    )
    with branch_scope(branch.id), system_scope(db_session):
        endpoint = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            entity_type="person",
            canonical_name="Branch endpoint",
        )
        db_session.add(endpoint)
        db_session.flush()
        for name, origin in (("Open link", visible), ("Restricted link", secret)):
            link = EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                from_entity_id=origin,
                to_entity_id=endpoint.id,
                relationship_type="related_to",
                review_status="accepted",
            )
            db_session.add(link)
            db_session.flush()
            record_branch_change(
                db_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                resource_kind="relationship",
                resource_id=link.id,
                display_name=name,
            )
    db_session.commit()
    ids = _change_ids(db_session, branch)
    base = f"/api/admin/pipelines/branches/{branch.id}/changes"

    review = user_client.get(base)
    assert review.status_code == 200, review.text
    assert "Open link" in review.text
    assert "Restricted link" not in review.text

    staged = user_client.post(
        f"{base}/stage", json={"staged": True, "change_ids": [str(ids["Open link"])]}
    )
    refused = user_client.post(
        f"{base}/stage", json={"staged": True, "change_ids": [str(ids["Restricted link"])]}
    )
    assert staged.status_code == 200, staged.text
    assert staged.json()["applied"] == 1
    assert refused.status_code == 404, refused.text
    assert "Restricted link" not in refused.text


@pytest.mark.asyncio
async def test_agent_branch_tool_never_names_a_hidden_change(
    db_session: Session, session_factory, normal_user: User, project: Project
) -> None:
    branch, secret, _, _ = _branch_with_one_restricted_record(db_session, project, normal_user)
    ids = _change_ids(db_session, branch)
    run_id = db_session.exec(
        select(ProjectBranchMergeRun.id).where(ProjectBranchMergeRun.branch_id == branch.id)
    ).one()
    tool = ProjectBranchTool(
        session_factory,
        project_id=project.id,
        user_id=normal_user.id,
        auth_user=AuthUser(
            user_id=str(normal_user.id),
            email=normal_user.email,
            display_name=normal_user.display_name,
            is_admin=False,
            tenant_id=project.tenant_id,
        ),
    )

    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(normal_user.id))),
        selected_branch_scope(branch.id),
    ):
        inspected = await tool.execute({"action": "inspect"})
        searched = await tool.execute({"action": "inspect", "search": "Secret"})
        shown = await tool.execute({"action": "show", "change_id": str(ids[SECRET])})
        run = await tool.execute({"action": "get_run", "run_id": str(run_id)})

    assert [row["name"] for row in inspected["changes"]] == [OPEN]
    assert inspected["change_page"]["hidden"] == 1
    assert searched["changes"] == []
    assert searched["change_page"]["total"] == 0
    assert shown == {"ok": False, "error": "branch change not found"}
    assert run["run"]["details_withheld"] is True
    for result in (inspected, searched, shown, run):
        assert SECRET not in json.dumps(result, default=str)
        assert str(secret) not in json.dumps(result, default=str)


def test_operation_type_definitions_stay_visible_when_project_rules_are_active(
    user_client: TestClient, db_session: Session, normal_user: User, project: Project
) -> None:
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Touchpoints")
    db_session.add(branch)
    db_session.flush()
    missing_run_id = uuid.uuid4()
    with branch_scope(branch.id):
        active_type = OntologyOperationTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            name="add_contact",
            display_name="Add contact",
            target_entity_type="person",
            execution_adapter="noop",
        )
        archived_type = OntologyOperationTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            name="legacy_log_touchpoint",
            display_name="Legacy log touchpoint",
            target_entity_type="touchpoint",
            execution_adapter="noop",
            status="archived",
        )
        db_session.add(active_type)
        db_session.add(archived_type)
        target = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            entity_type="person",
            canonical_name="Coach Target",
            aliases=[],
            properties={},
            source_locator={"url": f"https://example.test/{uuid.uuid4()}"},
        )
        secret_entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            entity_type="person",
            canonical_name=SECRET,
            aliases=[],
            properties={},
            source_locator={"url": f"https://example.test/{uuid.uuid4()}"},
        )
        db_session.add(target)
        db_session.add(secret_entity)
        db_session.flush()
        op_run = OntologyOperationRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            operation_type_id=active_type.id,
            operation_type_name=active_type.name,
            target_entity_id=target.id,
            status="succeeded",
            parameters={},
        )
        db_session.add(op_run)
        db_session.flush()
        for resource_id, name in (
            (active_type.id, active_type.display_name),
            (archived_type.id, archived_type.display_name),
            (op_run.id, "Ontology Operation"),
            (missing_run_id, "Ontology Operation"),
        ):
            record_branch_change(
                db_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                resource_kind="ontology_operation",
                resource_id=resource_id,
                display_name=name,
                details={"source": "branch_write_guard"},
            )
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    # Restricting a record makes ``lodge_project_operation_cleared`` false for non-cleared readers.
    defined = define_dimension(db_session, project, "staff_only", ["executive"])
    restrict_entity(db_session, defined, secret_entity.id, "executive")
    db_session.commit()

    review = user_client.get(f"/api/admin/pipelines/branches/{branch.id}/changes")
    assert review.status_code == 200, review.text
    body = review.json()
    names = [row["display_name"] for row in body["changes"]]
    assert "Add contact" in names
    assert "Legacy log touchpoint" in names
    assert "Add contact (run)" in names
    assert "Ontology Operation" not in names
    assert SECRET not in review.text
    # Restricted entity and unjudgeable missing run stay hidden while operation types stay visible.
    assert body["hidden_changes"] == 2
    assert str(missing_run_id) not in review.text


def test_review_payload_strips_internal_ledger_details_and_raw_graph_hash(
    user_client: TestClient, db_session: Session, normal_user: User, project: Project
) -> None:
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Clean review")
    db_session.add(branch)
    db_session.flush()
    raw_hash = "0120e913a7e284e58043b33fe8a5355d552f73ac9f99b6a53620b32d8fc8c22e"
    with branch_scope(branch.id):
        record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="app_workspace",
            resource_id=uuid.uuid4(),
            display_name="Acme Internal Ops",
            change_type="updated",
            details={
                "source": "branch_write_guard",
                "base_fingerprint": "416ae42c629b9683",
                "row_fingerprint": "8427decb6a116c27",
                "base_snapshot": {"source_files": {"src/App.tsx": "SECRET_APP_SOURCE_DUMP"}},
                "source_asset_id": str(uuid.uuid4()),
                "source_asset_kind": "ontology_operation",
                "lifecycle_action": "archive",
            },
        )
        record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="network_graph_projection",
            resource_id=uuid.uuid4(),
            display_name=raw_hash,
            details={"source": "branch_write_guard"},
        )
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    db_session.commit()

    review = user_client.get(f"/api/admin/pipelines/branches/{branch.id}/changes")
    assert review.status_code == 200, review.text
    assert "SECRET_APP_SOURCE_DUMP" not in review.text
    assert "branch_write_guard" not in review.text
    assert "base_snapshot" not in review.text
    assert "base_fingerprint" not in review.text
    assert "row_fingerprint" not in review.text
    assert "source_asset_id" not in review.text
    assert raw_hash not in review.text
    by_kind = {row["resource_kind"]: row for row in review.json()["changes"]}
    assert by_kind["app_workspace"]["details"] == {"lifecycle_action": "archive"}
    assert by_kind["network_graph_projection"]["display_name"] == "Network graph cache"
