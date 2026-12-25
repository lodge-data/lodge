"""Bounded branch inspection and exact-branch control-plane access."""

from __future__ import annotations

import re
import time
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, select

from backend.models.base import utcnow
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchCommit,
    ProjectBranchCommitEntry,
    ProjectBranchMergeRun,
)
from backend.models.projects.projects import Project
from backend.modules.project_branches.merge import (
    claim_branch_run,
    complete_branch_run,
    execute_branch_run,
)
from backend.modules.project_branches.stage_state import is_staged, load_stage_state

pytestmark = pytest.mark.integration
ROOT = "/api/admin/pipelines/branches"


def _branch(session: Session, project: Project, name: str) -> ProjectBranch:
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name=name)
    session.add(branch)
    session.flush()
    return branch


def _change(session: Session, branch: ProjectBranch, name: str, **values) -> ProjectBranchChange:
    resource_id = uuid.uuid4()
    change = ProjectBranchChange(
        tenant_id=branch.tenant_id,
        project_id=branch.project_id,
        branch_id=branch.id,
        resource_kind="entity",
        resource_id=resource_id,
        logical_resource_id=resource_id,
        display_name=name,
        after_fingerprint="new",
        **values,
    )
    session.add(change)
    return change


def _commit(session: Session, branch: ProjectBranch, message: str, age: int = 0):
    commit = ProjectBranchCommit(
        tenant_id=branch.tenant_id,
        project_id=branch.project_id,
        branch_id=branch.id,
        message=message,
        tree_fingerprint="tree",
        seq=1
        + len(
            session.exec(
                select(ProjectBranchCommit.id).where(ProjectBranchCommit.branch_id == branch.id)
            ).all()
        ),
        created_at=utcnow() - timedelta(days=age),
    )
    session.add(commit)
    session.flush()
    resource_id = uuid.uuid4()
    session.add(
        ProjectBranchCommitEntry(
            tenant_id=branch.tenant_id,
            project_id=branch.project_id,
            branch_id=branch.id,
            commit_id=commit.id,
            resource_kind="entity",
            resource_id=resource_id,
            logical_resource_id=resource_id,
            display_name=message,
            change_type="created",
            fingerprint="frozen",
            details={"evidence": "complete snapshot"},
        )
    )
    return commit


def test_review_defers_readiness_and_never_counts_ledger(
    db_session: Session,
    project: Project,
    admin_client: TestClient,
    monkeypatch,
) -> None:
    branch = _branch(db_session, project, "Cheap review")
    _change(db_session, branch, "Pending", staged=True, staged_fingerprint="new")
    db_session.commit()

    def forbidden(*args, **kwargs):
        pytest.fail("review must not execute readiness scans")

    import importlib

    for name in (
        "backend.modules.project_branches.branch_checks",
        "backend.modules.project_branches.merge",
        "backend.api.managed_pipelines.project_branches",
    ):
        module = importlib.import_module(name)
        for function in ("branch_checks", "branch_checks_with_conflicts", "bounded_branch_checks"):
            if hasattr(module, function):
                monkeypatch.setattr(module, function, forbidden)
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.lower())

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", capture)
    try:
        response = admin_client.get(f"{ROOT}/{branch.id}/changes")
    finally:
        event.remove(bind, "before_cursor_execute", capture)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ready"] is False
    assert body["checks_deferred"] is True
    # Only the bounded cross-project link checks run here, never the readiness scans.
    assert {check["name"]: check["status"] for check in body["checks"]} == {
        "foreign_link_targets": "passed",
        "foreign_inbound_links": "passed",
    }
    assert body["has_staged"] is True
    assert body["has_uncommitted"] is True
    for key in (
        "committed_count",
        "staged_count",
        "untracked_count",
        "modified_count",
        "total_changes",
    ):
        assert body[key] is None
    assert not any(
        re.search(r"\bcount\s*\(", sql) and "project_branch_" in sql for sql in statements
    ), statements


def test_review_pages_search_and_state_beyond_one_hundred(
    db_session: Session,
    project: Project,
    admin_client: TestClient,
) -> None:
    branch = _branch(db_session, project, "Paged review")
    other = _branch(db_session, project, "Other branch")
    expected = [_change(db_session, branch, f"Needle {i:03d}") for i in range(137)]
    _change(db_session, other, "Needle 000")
    _change(db_session, branch, "Needle staged", staged=True, staged_fingerprint="new")
    _change(db_session, branch, "Unrelated")
    db_session.commit()
    params = {"search": "nEeDlE", "state": "untracked", "limit": 100}
    first = admin_client.get(f"{ROOT}/{branch.id}/changes", params=params)
    second = admin_client.get(f"{ROOT}/{branch.id}/changes", params={**params, "offset": 100})
    assert first.status_code == second.status_code == 200
    a, b = first.json(), second.json()
    assert len(a["changes"]) == 100 and a["has_more"] and a["changes_truncated"]
    assert len(b["changes"]) == 37 and not b["has_more"]
    assert b["offset"] == 100
    ids = [row["id"] for row in a["changes"] + b["changes"]]
    assert ids == [str(row.id) for row in expected]
    assert len(set(ids)) == 137
    assert b["has_staged"] is True  # Availability describes the whole branch.


def test_review_clean_branch_has_no_pending_availability(
    db_session: Session,
    project: Project,
    admin_client: TestClient,
) -> None:
    branch = _branch(db_session, project, "Clean branch")
    _change(db_session, branch, "Committed", committed_fingerprint="new")
    db_session.commit()
    response = admin_client.get(f"{ROOT}/{branch.id}/changes")
    assert response.status_code == 200, response.text
    assert response.json()["has_staged"] is False
    assert response.json()["has_uncommitted"] is False
    assert response.json()["ready"] is False
    assert response.json()["checks_deferred"] is True


def test_slow_availability_preserves_page_commit_and_connection(
    db_session: Session,
    project: Project,
    admin_client: TestClient,
) -> None:
    branch = _branch(db_session, project, "Slow availability")
    _change(db_session, branch, "Visible committed row", committed_fingerprint="new")
    commit = _commit(db_session, branch, "Ready snapshot")
    db_session.commit()
    probes = []

    def delay_probe(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("SELECT EXISTS") and "project_branch_changes" in statement:
            probes.append(statement)
            return "SELECT pg_sleep(2)", {}
        return statement, parameters

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", delay_probe, retval=True)
    started = time.monotonic()
    try:
        response = admin_client.get(f"{ROOT}/{branch.id}/changes")
    finally:
        event.remove(bind, "before_cursor_execute", delay_probe)
    assert time.monotonic() - started < 2
    assert len(probes) == 1
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["has_staged"] is None and body["has_uncommitted"] is None
    assert body["commit_id"] == str(commit.id)
    assert body["changes"][0]["display_name"] == "Visible committed row"
    assert body["ready"] is False and body["checks_deferred"] is True
    # The next request still performs real probes; unknown is not a cached lie.
    recovered = admin_client.get(f"{ROOT}/{branch.id}/changes")
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["has_staged"] is False
    assert recovered.json()["has_uncommitted"] is False


@pytest.mark.parametrize("slow", [False, True])
def test_availability_restores_caller_timeout(db_session: Session, project: Project, slow):
    from backend.api.managed_pipelines.project_branch_review import review_availability

    branch = _branch(db_session, project, "Timeout restoration")
    db_session.execute(text("SET LOCAL statement_timeout = '1500ms'"))

    def delay(conn, cursor, statement, parameters, context, executemany):
        if slow and statement.startswith("SELECT EXISTS"):
            return "SELECT pg_sleep(2)", {}
        return statement, parameters

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", delay, retval=True)
    try:
        assert review_availability(db_session, branch) == ((None, None) if slow else (False, False))
    finally:
        event.remove(bind, "before_cursor_execute", delay)
    assert db_session.execute(text("SHOW statement_timeout")).scalar_one() == "1500ms"
    assert db_session.get(ProjectBranch, branch.id) is not None


def test_availability_does_not_swallow_other_database_failures(
    db_session: Session,
    project: Project,
):
    from backend.api.managed_pipelines.project_branch_review import review_availability

    branch = _branch(db_session, project, "Connection error")

    def fail(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("SELECT EXISTS"):
            raise OperationalError(statement, parameters, RuntimeError("connection failed"))

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", fail)
    try:
        with pytest.raises(OperationalError, match="connection failed"):
            review_availability(db_session, branch)
    finally:
        event.remove(bind, "before_cursor_execute", fail)


@pytest.mark.parametrize("state", ["untracked", "modified", "staged", "committed", "deleted"])
def test_review_state_and_literal_search_filters(
    db_session: Session,
    project: Project,
    admin_client: TestClient,
    state: str,
) -> None:
    branch = _branch(db_session, project, "State filters")
    values = {
        "untracked": {},
        "modified": {"committed_fingerprint": "old"},
        "staged": {"staged": True, "staged_fingerprint": "new"},
        "committed": {"committed_fingerprint": "new"},
        "deleted": {"change_type": "deleted"},
    }
    rows = {
        key: _change(db_session, branch, f"literal%_ {key}", **value)
        for key, value in values.items()
    }
    _change(db_session, branch, "literalXX decoy", **values[state])
    db_session.commit()
    response = admin_client.get(
        f"{ROOT}/{branch.id}/changes",
        params={"state": state, "search": "literal%_", "kind": "entity"},
    )
    assert response.status_code == 200, response.text
    assert [row["id"] for row in response.json()["changes"]] == [str(rows[state].id)]


def test_history_and_snapshots_use_requested_branch_without_switching_header(
    db_session: Session,
    project: Project,
    admin_client: TestClient,
) -> None:
    active = _branch(db_session, project, "Active A")
    viewed = _branch(db_session, project, "Viewed B")
    foreign = _commit(db_session, active, "A secret")
    old = _commit(db_session, viewed, "B old", age=1)
    recent = _commit(db_session, viewed, "B recent")
    active_change = _change(db_session, active, "A working")
    viewed_change = _change(db_session, viewed, "B working")
    db_session.commit()
    admin_client.headers["X-Lodge-Branch-Id"] = str(active.id)
    try:
        history = admin_client.get(f"{ROOT}/{viewed.id}/commits")
        assert history.status_code == 200, history.text
        assert [row["id"] for row in history.json()] == [str(recent.id), str(old.id)]
        page = admin_client.get(f"{ROOT}/{viewed.id}/commits", params={"limit": 1, "offset": 1})
        assert [row["id"] for row in page.json()] == [str(old.id)]
        snapshot = admin_client.get(
            f"{ROOT}/{viewed.id}/changes", params={"commit_id": str(old.id)}
        )
        assert snapshot.status_code == 200, snapshot.text
        assert snapshot.json()["changes"][0]["display_name"] == "B old"
        assert snapshot.json()["changes"][0]["state"] == "committed"
        assert snapshot.json()["changes"][0]["details"] == {"evidence": "complete snapshot"}
        for commit_id in (foreign.id, uuid.uuid4()):
            denied = admin_client.get(
                f"{ROOT}/{viewed.id}/changes", params={"commit_id": str(commit_id)}
            )
            assert denied.status_code == 404, denied.text
        for branch, change in ((viewed, viewed_change), (active, active_change)):
            response = admin_client.get(f"{ROOT}/{branch.id}/changes")
            assert response.status_code == 200, response.text
            assert [row["id"] for row in response.json()["changes"]] == [str(change.id)]
        assert admin_client.headers["X-Lodge-Branch-Id"] == str(active.id)
        db_session.refresh(active)
        db_session.refresh(viewed)
        assert active.status == viewed.status == "active"
    finally:
        del admin_client.headers["X-Lodge-Branch-Id"]


@pytest.mark.parametrize("suffix", ["changes", "commits"])
def test_review_and_history_refuse_inaccessible_project(
    db_session: Session,
    project: Project,
    user_client: TestClient,
    suffix: str,
) -> None:
    branch = _branch(db_session, project, "Private branch")
    _commit(db_session, branch, "Private commit")
    db_session.commit()
    response = user_client.get(f"{ROOT}/{branch.id}/{suffix}")
    assert response.status_code in {403, 404}, response.text


@pytest.mark.parametrize("action", ["stage", "unstage", "commit"])
def test_prepare_api_enqueues_new_actions_with_message(
    db_session: Session,
    project: Project,
    admin_client: TestClient,
    monkeypatch,
    action: str,
) -> None:
    branch = _branch(db_session, project, f"Queue {action}")
    active = _branch(db_session, project, f"Header branch for {action}")
    initially_staged = action != "stage"
    active_change = _change(
        db_session,
        active,
        "Leave A alone",
        staged=initially_staged,
        staged_fingerprint="new" if initially_staged else None,
    )
    target_change = _change(
        db_session,
        branch,
        "Prepare B",
        staged=initially_staged,
        staged_fingerprint="new" if initially_staged else None,
    )
    db_session.commit()
    dispatched = []
    monkeypatch.setattr(
        "backend.api.managed_pipelines.project_branches.run_project_branch_actor.send",
        dispatched.append,
    )
    headers = {"X-Lodge-Branch-Id": str(active.id)}
    response = admin_client.post(
        f"{ROOT}/{branch.id}/merge-runs",
        json={"action": action, "message": "Freeze work"},
        headers=headers,
    )
    assert response.status_code == 202, response.text
    assert response.json()["action"] == action
    assert response.json()["status"] == "queued"
    assert dispatched == [response.json()["id"]]
    if action == "commit":
        assert response.json()["report"]["message"] == "Freeze work"
    db_session.expire_all()
    assert active.status == "active" and branch.status == "merging"
    run = db_session.get(ProjectBranchMergeRun, uuid.UUID(response.json()["id"]))
    claimed = claim_branch_run(db_session, run_id=run.id)
    assert claimed is not None
    report = execute_branch_run(db_session, run=claimed)
    complete_branch_run(db_session, run=claimed, lease_token=claimed.lease_token, report=report)
    db_session.expire_all()
    assert is_staged(target_change, load_stage_state(db_session, branch.id)) is (action == "stage")
    assert target_change.committed_fingerprint == ("new" if action == "commit" else None)
    assert is_staged(active_change, load_stage_state(db_session, active.id)) is initially_staged
    assert active_change.committed_fingerprint is None
    assert active.status == branch.status == "active"
    response = admin_client.get(f"{ROOT}/{active.id}/changes", headers=headers)
    assert response.status_code == 200, response.text
    assert [row["id"] for row in response.json()["changes"]] == [str(active_change.id)]


def test_header_branch_cannot_authorize_mutating_another_project(
    db_session: Session,
    project: Project,
    normal_user,
    user_client: TestClient,
    monkeypatch,
) -> None:
    owned = Project(tenant_id=project.tenant_id, name="User project", owner_id=normal_user.id)
    db_session.add(owned)
    db_session.flush()
    active = _branch(db_session, owned, "Authorized header")
    private = _branch(db_session, project, "Unauthorized target")
    change = _change(db_session, private, "Private pending")
    db_session.commit()
    dispatched = []
    monkeypatch.setattr(
        "backend.api.managed_pipelines.project_branches.run_project_branch_actor.send",
        dispatched.append,
    )
    response = user_client.post(
        f"{ROOT}/{private.id}/merge-runs",
        json={"action": "stage"},
        headers={"X-Lodge-Branch-Id": str(active.id)},
    )
    assert response.status_code in {403, 404}, response.text
    assert dispatched == []
    db_session.expire_all()
    assert active.status == private.status == "active"
    assert change.staged is False


def test_single_change_staging_uses_target_branch_and_refuses_foreign_change(
    db_session: Session,
    project: Project,
    admin_client: TestClient,
) -> None:
    active = _branch(db_session, project, "Header A")
    viewed = _branch(db_session, project, "Target B")
    a = _change(db_session, active, "A pending")
    b = _change(db_session, viewed, "B pending")
    db_session.commit()
    headers = {"X-Lodge-Branch-Id": str(active.id)}
    response = admin_client.patch(
        f"{ROOT}/{viewed.id}/changes/{b.id}",
        json={"staged": True},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["staged"] is True
    denied = admin_client.patch(
        f"{ROOT}/{viewed.id}/changes/{a.id}",
        json={"staged": True},
        headers=headers,
    )
    assert denied.status_code == 404, denied.text
    db_session.expire_all()
    assert b.staged is True and a.staged is False
