"""API-key merges into Main: the merge:branches grant, isolation, and audit.

An API key may run Check & merge only when it was granted ``merge:branches``.
The merge itself is the UI's path, so these tests drive the worker exactly as
the branch acceptance tests do: claim, execute, complete (or fail).
"""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException, Response
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.api.managed_pipelines.project_branch_contracts import ProjectBranchMergeCreate
from backend.api.managed_pipelines.project_branch_merge import merge_project_branch
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.security.sql_safety import build_data_table_name
from backend.models.access.users import User
from backend.models.assets.provenance_operations import ProvenanceOperation
from backend.models.events.domain_events import DomainEvent
from backend.models.project_branches import ProjectBranch, ProjectBranchMergeRun
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.api_keys.service import issue_api_key
from backend.modules.permissions.members import add_member
from backend.modules.project_branches.branches import (
    commit_staged_changes,
    latest_branch_commit,
    record_branch_change,
    set_change_staged,
)
from backend.modules.project_branches.merge import (
    claim_branch_run,
    complete_branch_run,
    execute_branch_run,
)
from backend.modules.project_branches.merge_run_results import fail_branch_run
from backend.modules.project_branches.service import create_project_branch
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID

pytestmark = pytest.mark.integration

MERGE = ["read:projects", "write:branches", "merge:branches"]
NO_MERGE = ["read:projects", "write:branches"]


@pytest.fixture(autouse=True)
def _no_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    for module in ("project_branch_merge", "project_branches"):
        monkeypatch.setattr(
            f"backend.api.managed_pipelines.{module}.run_project_branch_actor.send",
            lambda *_args, **_kwargs: None,
        )


def _editor(session: Session, project: Project, *, tenant_id: uuid.UUID | None) -> User:
    user = User(
        id=uuid.uuid4(),
        email=f"agent-{uuid.uuid4().hex[:8]}@test.local",
        display_name="Agent owner",
        hashed_password="x",
        is_active=True,
        tenant_id=tenant_id,
    )
    session.add(user)
    session.flush()
    add_member(session, project_id=project.id, user_id=user.id, role="editor")
    session.commit()
    return user


def _key(
    session: Session,
    owner: User,
    scopes: list[str],
    *,
    projects: list[Project] | None,
) -> tuple[dict[str, str], uuid.UUID]:
    issued = issue_api_key(
        session,
        name=f"agent-{uuid.uuid4().hex[:8]}",
        created_by=owner.id,
        user_id=owner.id,
        tenant_id=owner.tenant_id,
        project_ids=None if projects is None else [project.id for project in projects],
        scopes=scopes,
    )
    session.commit()
    return {"Authorization": f"Bearer {issued.plaintext}"}, issued.id


def _committed_branch(
    session: Session, project: Project, actor: User, *, table_name: str = "Teams"
) -> ProjectBranch:
    """A branch with one committed datatable, ready for Check & merge."""

    branch = create_project_branch(
        session, project=project, name=f"agent-{uuid.uuid4().hex[:8]}", actor_id=actor.id
    )
    session.flush()
    with project_branch_scope(branch.id):
        table = DataTable(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            display_name=table_name,
            pg_table_name=build_data_table_name(project.id, uuid.uuid4().hex[:12]),
            columns=[{"name": "name", "type": "text"}],
            row_count=3,
            source_filename="teams.csv",
        )
        session.add(table)
        session.flush()
        change = record_branch_change(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="datatable",
            resource_id=table.id,
            display_name=table.display_name,
        )
    assert change is not None
    set_change_staged(session, branch=branch, change_id=change.id, staged=True, actor_id=actor.id)
    commit_staged_changes(session, branch=branch, actor_id=actor.id, message="Add teams")
    session.commit()
    return branch


def _run_worker(session: Session, run_id: str) -> ProjectBranchMergeRun:
    """Run the queued merge the way the branch worker does, failure included."""

    run = claim_branch_run(session, run_id=uuid.UUID(run_id))
    assert run is not None and run.lease_token is not None
    lease = run.lease_token
    try:
        report = execute_branch_run(session, run=run)
    except ValueError as exc:
        session.rollback()
        failing = session.get(ProjectBranchMergeRun, run.id)
        assert failing is not None
        fail_branch_run(session, run=failing, lease_token=lease, message=str(exc))
        session.commit()
    else:
        complete_branch_run(session, run=run, lease_token=lease, report=report)
    session.expire_all()
    stored = session.get(ProjectBranchMergeRun, run.id)
    assert stored is not None
    return stored


def _merge(client: TestClient, branch_id: uuid.UUID, headers: dict[str, str], **body):
    return client.post(
        f"/api/admin/pipelines/branches/{branch_id}/merge", json=body, headers=headers
    )


def test_granted_key_merges_through_check_and_merge_and_is_audited(
    client: TestClient, db_session: Session, project: Project
) -> None:
    owner = _editor(db_session, project, tenant_id=DEFAULT_TEST_TENANT_ID)
    headers, key_id = _key(db_session, owner, MERGE, projects=[project])
    branch = _committed_branch(db_session, project, owner)

    started = _merge(client, branch.id, headers)
    assert started.status_code == 202, started.text
    body = started.json()
    assert body["action"] == "merge" and body["status"] == "queued"
    assert body["requested_by"] == str(owner.id)
    via = body["report"]["requested_via"]
    assert via == {
        "channel": "api_key",
        "api_key_id": str(key_id),
        "principal_kind": "user",
        "principal_id": str(owner.id),
    }

    run = _run_worker(db_session, body["id"])
    assert run.status == "succeeded", run.error
    # The same post-merge verification the UI merge records.
    assert run.report["verification"]["status"] == "verified"

    polled = client.get(f"/api/admin/pipelines/branch-runs/{run.id}", headers=headers)
    assert polled.status_code == 200, polled.text
    assert polled.json()["status"] == "succeeded"
    assert polled.json()["verification"]["status"] == "verified"

    operations = db_session.exec(
        select(ProvenanceOperation).where(
            ProvenanceOperation.run_id == run.id,
            ProvenanceOperation.operation_type == "branch_merge",
        )
    ).all()
    assert operations
    assert all(op.metadata_json.get("requested_via") == via for op in operations)
    assert all(op.actor_user_id == owner.id for op in operations)
    events = db_session.exec(
        select(DomainEvent).where(
            DomainEvent.verb == "asset.branch_merged",
            DomainEvent.project_id == project.id,
        )
    ).all()
    assert events and all(event.payload.get("requested_via") == via for event in events)

    # A retry after success is idempotent: the finished run, not a second merge.
    again = _merge(client, branch.id, headers)
    assert again.status_code == 200, again.text
    assert again.json()["id"] == str(run.id)


def test_key_without_the_grant_is_refused_with_the_way_forward(
    client: TestClient, db_session: Session, project: Project
) -> None:
    owner = _editor(db_session, project, tenant_id=DEFAULT_TEST_TENANT_ID)
    branch = _committed_branch(db_session, project, owner)
    scoped, _ = _key(db_session, owner, NO_MERGE, projects=[project])
    # A tenant-wide key reaches unpublished routes, so the internal merge route
    # must enforce the grant itself, not rely on the public manifest.
    tenant_wide, _ = _key(db_session, owner, NO_MERGE, projects=None)

    for headers in (scoped, tenant_wide):
        refused = _merge(client, branch.id, headers)
        assert refused.status_code == 403, refused.text
        detail = refused.json()["detail"]
        assert "merge:branches" in detail and "Check & merge" in detail

    refused = client.post(
        f"/api/admin/pipelines/branches/{branch.id}/merge-runs",
        json={"action": "merge"},
        headers=tenant_wide,
    )
    # merge-runs is the browser's branch job route, outside the reviewed key
    # contract: a key is refused before the merge-permission check is reached.
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == "This operation is not available to API keys."
    assert (
        db_session.exec(
            select(ProjectBranchMergeRun).where(ProjectBranchMergeRun.branch_id == branch.id)
        ).first()
        is None
    )


def test_the_merge_route_itself_refuses_an_ungranted_key() -> None:
    """The route enforces the grant, not only the public manifest boundary."""

    key = AuthUser(
        user_id=str(uuid.uuid4()),
        email="agent@test.local",
        display_name="agent",
        granted_scopes=["write:branches"],
        api_key_id=uuid.uuid4(),
    )
    with pytest.raises(HTTPException) as refused:
        merge_project_branch(uuid.uuid4(), ProjectBranchMergeCreate(), Response(), key)
    assert refused.value.status_code == 403
    assert "merge:branches" in str(refused.value.detail)


def test_key_cannot_merge_outside_its_projects_or_tenant(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    provisioned_tenant,
) -> None:
    owner = _editor(db_session, project, tenant_id=DEFAULT_TEST_TENANT_ID)
    branch = _committed_branch(db_session, project, owner)

    # Same owner, but the key is confined to another project.
    other = Project(
        id=uuid.uuid4(),
        tenant_id=DEFAULT_TEST_TENANT_ID,
        name="Elsewhere",
        owner_id=admin_user.id,
    )
    db_session.add(other)
    db_session.commit()
    add_member(db_session, project_id=other.id, user_id=owner.id, role="editor")
    db_session.commit()
    confined, _ = _key(db_session, owner, MERGE, projects=[other])
    assert _merge(client, branch.id, confined).status_code in (403, 404)

    # A granted key of another tenant, even one naming this project id.
    foreign_project = Project(
        id=uuid.uuid4(),
        tenant_id=provisioned_tenant.id,
        name="Foreign",
        owner_id=admin_user.id,
    )
    db_session.add(foreign_project)
    db_session.commit()
    foreigner = _editor(db_session, foreign_project, tenant_id=provisioned_tenant.id)
    branch_id = branch.id
    foreign_keys = [
        _key(db_session, foreigner, MERGE, projects=projects)[0]
        for projects in (None, [foreign_project, project])
    ]
    for headers in foreign_keys:
        # The app shares this test's session. Under the foreign tenant, row
        # security hides this tenant's rows, so instances the session already
        # holds must not be refreshed there; a real request starts empty.
        db_session.expunge_all()
        refused = _merge(client, branch_id, headers)
        assert refused.status_code == 404, refused.text

    assert (
        db_session.exec(
            select(ProjectBranchMergeRun).where(ProjectBranchMergeRun.branch_id == branch_id)
        ).first()
        is None
    )


def test_conflicting_branch_is_refused_by_the_check(
    client: TestClient, db_session: Session, project: Project
) -> None:
    owner = _editor(db_session, project, tenant_id=DEFAULT_TEST_TENANT_ID)
    headers, _ = _key(db_session, owner, MERGE, projects=[project])
    branch = _committed_branch(db_session, project, owner, table_name="Rosters")
    db_session.add(
        DataTable(
            tenant_id=project.tenant_id,
            project_id=project.id,
            display_name="Rosters",
            pg_table_name=build_data_table_name(project.id, uuid.uuid4().hex[:12]),
            columns=[{"name": "name", "type": "text"}],
            row_count=3,
            source_filename="rosters.csv",
        )
    )
    db_session.commit()

    started = _merge(client, branch.id, headers)
    assert started.status_code == 202, started.text
    run = _run_worker(db_session, started.json()["id"])

    assert run.status == "failed"
    assert run.error is not None and run.error.startswith("branch checks failed")
    failed = [c["name"] for c in run.report["checks"]["checks"] if c["status"] == "failed"]
    assert "no_live_name_conflicts" in failed
    polled = client.get(f"/api/admin/pipelines/branch-runs/{run.id}", headers=headers)
    assert polled.json()["status"] == "failed"
    db_session.refresh(branch)
    assert branch.status == "active" and branch.merged_at is None


def test_concurrent_merges_of_one_branch_share_one_run(
    client: TestClient, db_session: Session, project: Project
) -> None:
    owner = _editor(db_session, project, tenant_id=DEFAULT_TEST_TENANT_ID)
    headers, _ = _key(db_session, owner, MERGE, projects=[project])
    branch = _committed_branch(db_session, project, owner)

    first = _merge(client, branch.id, headers)
    second = _merge(client, branch.id, headers)
    assert first.status_code == second.status_code == 202, second.text
    assert first.json()["id"] == second.json()["id"]
    runs = db_session.exec(
        select(ProjectBranchMergeRun).where(ProjectBranchMergeRun.branch_id == branch.id)
    ).all()
    assert len(runs) == 1

    # Any other branch job while the merge is active is refused, as in the UI.
    other = client.post(
        f"/api/admin/pipelines/branches/{branch.id}/merge-runs",
        json={"action": "delete", "confirm_committed": True},
        headers=headers,
    )
    assert other.status_code in (403, 409), other.text


def test_merge_refuses_a_commit_the_caller_did_not_review(
    client: TestClient, db_session: Session, project: Project
) -> None:
    owner = _editor(db_session, project, tenant_id=DEFAULT_TEST_TENANT_ID)
    headers, _ = _key(db_session, owner, MERGE, projects=[project])
    branch = _committed_branch(db_session, project, owner)

    refused = _merge(client, branch.id, headers, expected_commit_id=str(uuid.uuid4()))
    assert refused.status_code == 409, refused.text
    assert "review the latest commit" in refused.json()["detail"]
    db_session.refresh(branch)
    assert branch.status == "active"
    assert (
        db_session.exec(
            select(ProjectBranchMergeRun).where(ProjectBranchMergeRun.branch_id == branch.id)
        ).first()
        is None
    )

    reviewed = latest_branch_commit(db_session, branch)
    assert reviewed is not None
    accepted = _merge(client, branch.id, headers, expected_commit_id=str(reviewed.id))
    assert accepted.status_code == 202, accepted.text
    assert accepted.json()["report"]["commit_id"] == str(reviewed.id)
