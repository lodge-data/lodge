"""Readiness kept per commit gives the full check's verdict and makes merges O(delta).

Every commit asks for a readiness refresh (``readiness_refresh``), which the
worker runs through ``stored_branch_checks``. These tests run the refresh
where the worker would, after each commit, and check that the merge-time
verdict still equals the full check's, and that a merge after commits
re-checks only what changed since the last refresh.
"""

from __future__ import annotations

import random
import uuid

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.project_branch_readiness import ProjectBranchReadiness
from backend.models.project_branches import ProjectBranchChange
from backend.models.projects.projects import Project
from backend.modules.project_branches import (
    branch_checks_global,
    branch_checks_regular,
    readiness_store,
)
from backend.modules.project_branches.branch_checks import branch_checks_with_conflicts
from backend.modules.project_branches.branches import (
    commit_staged_changes,
    latest_branch_commit,
    stage_changes,
)
from backend.modules.project_branches.readiness_refresh import refresh_branch_readiness
from backend.modules.project_branches.readiness_store import (
    install_readiness_log_triggers,
    stored_branch_checks,
)
from backend.tests.integration.branches.test_branch_readiness_store import _commit_all, _verdict, _World
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.integration


def _merge_time(session: Session, world: _World, full_check=branch_checks_with_conflicts):
    return stored_branch_checks(
        session, world.branch, full_check=full_check, include_absent_deletion_conflicts=False
    )


def _commit_pending(session: Session, world: _World) -> None:
    """Stage what is not yet committed and commit it."""

    pending = session.exec(
        select(ProjectBranchChange).where(
            ProjectBranchChange.branch_id == world.branch.id,
            col(ProjectBranchChange.after_fingerprint).is_distinct_from(
                col(ProjectBranchChange.committed_fingerprint)
            ),
        )
    ).all()
    stage_changes(session, branch=world.branch, changes=pending, staged=True, actor_id=None)
    commit_staged_changes(session, branch=world.branch, actor_id=None, message="Work")
    session.commit()


def _no_full_check(*_args, **_kwargs):
    raise AssertionError("the merge ran the full readiness check")


@pytest.mark.parametrize("seed", range(8))
def test_readiness_refreshed_per_commit_matches_the_full_check(
    db_session: Session, project: Project, seed: int
) -> None:
    with schema_owner(db_session):
        install_readiness_log_triggers(db_session)
    world = _World(db_session, project, random.Random(100 + seed))
    ops: list[str] = []
    refreshed = 0
    for _ in range(50):
        op = world.step()
        ops.append(op)
        if op == "commit":
            report = refresh_branch_readiness(db_session, world.branch.id)
            refreshed += report is not None
        try:
            world.compare()
        except AssertionError as error:
            raise AssertionError(f"seed {seed} after {ops}") from error
    assert refreshed, ops


def test_a_merge_after_commits_rechecks_only_the_delta(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    with schema_owner(db_session):
        install_readiness_log_triggers(db_session)
    world = _World(db_session, project, random.Random(0))
    with selected_branch_scope(world.branch.id):
        ids = [world._entity(f"bulk_{n}", branch=True).id for n in range(1_500)]
    db_session.commit()
    _commit_all(world)

    # A branch without a stored verdict gets the full check once, off the merge path.
    first = refresh_branch_readiness(db_session, world.branch.id)
    assert first is not None and first["readiness"]["mode"] == "full"
    assert first["ready"], first["checks"]

    checked: list[int] = []
    per_entry = readiness_store._regular_checks_for_entries

    def counting(session, branch, commit, entries, **kwargs):
        checked.append(len(entries))
        return per_entry(session, branch, commit, entries, **kwargs)

    monkeypatch.setattr(readiness_store, "_regular_checks_for_entries", counting)
    with selected_branch_scope(world.branch.id):
        row = db_session.get(Entity, ids[7])
        assert row is not None
        row.properties = {"edited": True}
        db_session.add(row)
        db_session.flush()
    db_session.commit()
    _commit_pending(db_session, world)
    second = refresh_branch_readiness(db_session, world.branch.id)
    assert second is not None and second["readiness"]["mode"] == "incremental"
    assert second["readiness"]["rechecked"] == 1
    assert sum(checked) == 1

    # The merge finds the verdict of its commit and re-checks nothing.
    checked.clear()
    report, conflicts = _merge_time(db_session, world, full_check=_no_full_check)
    assert report["readiness"] == {
        "mode": "incremental",
        "from_commit_id": str(latest_branch_commit(db_session, world.branch).id),
        "rechecked": 0,
    }
    assert sum(checked) == 0
    assert _verdict(report, conflicts) == _verdict(
        *branch_checks_with_conflicts(
            db_session, world.branch, include_absent_deletion_conflicts=False
        )
    )


def test_a_verdict_held_back_only_by_open_runs_is_stored(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A materialization running at commit time must not force the merge to walk everything."""

    with schema_owner(db_session):
        install_readiness_log_triggers(db_session)
    world = _World(db_session, project, random.Random(1))
    with selected_branch_scope(world.branch.id):
        world._entity("while_running", branch=True)
    db_session.commit()
    _commit_all(world)
    running = [("materialization", uuid.uuid4())]
    for module in (branch_checks_global, branch_checks_regular):
        monkeypatch.setattr(module, "open_branch_runs", lambda _session: running)
    report = refresh_branch_readiness(db_session, world.branch.id)
    assert report is not None and not report["ready"]
    assert [c["name"] for c in report["checks"] if c["status"] == "failed"] == ["runs_settled"]
    stored = db_session.get(ProjectBranchReadiness, world.branch.id)
    assert stored is not None
    assert stored.commit_id == latest_branch_commit(db_session, world.branch).id

    running.clear()
    report, conflicts = _merge_time(db_session, world, full_check=_no_full_check)
    assert report["ready"] and report["readiness"]["mode"] == "incremental"
    assert _verdict(report, conflicts) == _verdict(
        *branch_checks_with_conflicts(
            db_session, world.branch, include_absent_deletion_conflicts=False
        )
    )


def test_an_older_verdict_never_replaces_a_newer_one(db_session: Session, project: Project) -> None:
    with schema_owner(db_session):
        install_readiness_log_triggers(db_session)
    world = _World(db_session, project, random.Random(2))
    with selected_branch_scope(world.branch.id):
        world._entity("first", branch=True)
    db_session.commit()
    _commit_all(world)
    older = latest_branch_commit(db_session, world.branch)
    with selected_branch_scope(world.branch.id):
        world._entity("second", branch=True)
    db_session.commit()
    _commit_all(world)
    assert refresh_branch_readiness(db_session, world.branch.id) is not None
    newer = latest_branch_commit(db_session, world.branch)
    mark = readiness_store.take_watermark(db_session)
    readiness_store._store(db_session, world.branch, older, mark, [])
    db_session.commit()
    stored = db_session.get(ProjectBranchReadiness, world.branch.id)
    assert stored is not None and stored.commit_id == newer.id


def test_a_commit_requests_one_refresh_after_it_commits(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[str] = []
    monkeypatch.setattr(
        "backend.workers.project_branch_readiness.refresh_branch_readiness_actor.send",
        sent.append,
    )
    world = _World(db_session, project, random.Random(3))
    with selected_branch_scope(world.branch.id):
        world._entity("queued", branch=True)
    db_session.commit()
    with selected_branch_scope(world.branch.id):
        world._branch_step("commit", [])
        assert sent == []
    db_session.commit()
    assert sent == [str(world.branch.id)]
