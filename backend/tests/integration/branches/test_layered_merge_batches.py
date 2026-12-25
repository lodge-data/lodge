"""Pre-flip batches of the layered merge: invisible to Main, cancellable, resumable.

Batches of one row make every stage span several committed batches. A
checkpoint stops the run at the first or second batch of each stage (and in
the flip); cancelling must hand back the branch row for row, and a worker that
dies must be able to resume the same run to the same Main.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.project_branches.merge_classes import LAYERED_TABLES
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.project_branches import merge_layered_plan
from backend.modules.project_branches.branch_runs import request_branch_run_cancel
from backend.modules.project_branches.foreign_target_triggers import (
    install_foreign_target_triggers,
)
from backend.modules.project_branches.foreign_targets import foreign_targets
from backend.modules.project_branches.merge import BranchRunCancelled
from backend.modules.project_branches.merge_layered import restore_unfinished_merge
from backend.modules.project_branches.merge_layered_plan import STAGES
from backend.modules.project_branches.merge_run_results import fail_branch_run
from backend.tests.support.layered_goldens import layered_golden
from backend.tests.support.layered_merge_fixture import (
    build_layered_merge_fixture,
    claim_merge,
    run_merge,
)
from backend.tests.support.main_visible_state import main_visible_state
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.integration

GOLDEN = "layered_merge_main_state.json"
# (pre-flip stages finished, checkpoints into the next stage); len(STAGES) is the flip.
STOPS = [(done, calls) for done in range(len(STAGES) + 1) for calls in (1, 2)]


class _Stopped(Exception):
    pass


def _branch_rows(session: Session, project: Project) -> dict[str, list[str]]:
    """Every row of the project in the layered tables and the change ledger, raw."""

    rows: dict[str, list[str]] = {}
    for table in [*LAYERED_TABLES, "project_branch_changes"]:
        columns = (
            session.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = :table ORDER BY column_name"
                ),
                {"table": table},
            )
            .scalars()
            .all()
        )
        scope = (
            "project_id = :project"
            if "project_id" in columns
            else "project_branch_id IN "
            "(SELECT id FROM project_branches WHERE project_id = :project)"
        )
        rows[table] = sorted(
            json.dumps(dict(row._mapping), default=str, sort_keys=True)
            for row in session.execute(
                text(f"SELECT * FROM {table} WHERE {scope}"), {"project": project.id}
            )
        )
    return rows


def _stopper(
    session: Session, run: Any, stop: tuple[int, int], main: dict[str, Any], state: Any
) -> Any:
    done_target, calls_target = stop
    calls = 0

    def checkpoint() -> None:
        nonlocal calls
        layered = (run.report or {}).get("layered")
        done = len(layered["done"]) if layered else -1
        if 0 <= done < len(STAGES):
            # Nothing a pre-flip batch writes is Main-visible.
            assert state() == main
        if done == done_target:
            calls += 1
        # A stage with a single batch moves on before its second checkpoint.
        if done > done_target or (done == done_target and calls >= calls_target):
            raise _Stopped(f"stopped after {done} stages")

    return checkpoint


@pytest.fixture
def world(db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch) -> Any:
    with schema_owner(db_session):
        install_foreign_target_triggers(db_session)
    monkeypatch.setattr(merge_layered_plan, "BATCH_SIZE", 1)
    for module in ("merge_layered_batches", "merge_layered_foreign"):
        monkeypatch.setattr(
            f"backend.modules.project_branches.{module}.BATCH_SIZE", 1, raising=True
        )
    fixture = build_layered_merge_fixture(db_session, project)

    def state() -> dict[str, Any]:
        return main_visible_state(
            db_session, project_id=project.id, tenant_id=project.tenant_id, labels=fixture.labels
        )

    return fixture, state


@pytest.mark.parametrize("stop", STOPS, ids=lambda stop: f"after{stop[0]}-call{stop[1]}")
def test_cancel_hands_back_the_branch_exactly(
    db_session: Session, project: Project, world: Any, stop: tuple[int, int]
) -> None:
    fixture, state = world
    before_rows = _branch_rows(db_session, project)
    before_main = state()
    before_registry = foreign_targets(db_session, fixture.branch.id, live_only=True)
    run = claim_merge(db_session, fixture)
    with pytest.raises(_Stopped):
        run_merge(
            db_session,
            fixture,
            run=run,
            checkpoint=_stopper(db_session, run, stop, before_main, state),
        )
    db_session.rollback()
    db_session.refresh(run)
    run.cancel_requested = True
    db_session.add(run)
    db_session.commit()
    fail_branch_run(db_session, run=run, lease_token=run.lease_token, message="cancelled")
    db_session.expire_all()

    assert db_session.get(ProjectBranch, fixture.branch.id).status == "active"
    assert _branch_rows(db_session, project) == before_rows
    assert state() == before_main
    assert foreign_targets(db_session, fixture.branch.id, live_only=True) == before_registry
    assert not db_session.execute(
        text(
            "SELECT id FROM project_branches WHERE project_id = :project "
            "AND purpose = 'merge_residual'"
        ),
        {"project": project.id},
    ).all()
    assert run.status == "cancelled"


@pytest.mark.parametrize("stop", STOPS, ids=lambda stop: f"after{stop[0]}-call{stop[1]}")
def test_a_resumed_run_finishes_with_the_same_main(
    db_session: Session, project: Project, world: Any, stop: tuple[int, int]
) -> None:
    fixture, state = world
    before_main = state()
    run = claim_merge(db_session, fixture)
    with pytest.raises(_Stopped):
        run_merge(
            db_session,
            fixture,
            run=run,
            checkpoint=_stopper(db_session, run, stop, before_main, state),
        )
    # The worker died: its open batch rolls back, the committed ones stay.
    db_session.rollback()
    db_session.refresh(run)
    run_merge(db_session, fixture, run=run)
    golden = layered_golden(GOLDEN)
    after = state()
    for table in sorted(set(golden) | set(after)):
        assert after.get(table) == golden.get(table), table


def test_cancel_before_any_batch_needs_no_restore(
    db_session: Session, project: Project, world: Any
) -> None:
    fixture, _state = world
    run = claim_merge(db_session, fixture)

    def cancel() -> None:
        raise BranchRunCancelled("cancelled during readiness")

    with pytest.raises(BranchRunCancelled):
        run_merge(db_session, fixture, run=run, checkpoint=cancel)
    db_session.rollback()
    db_session.refresh(run)
    assert "layered" not in (run.report or {})


def test_a_new_run_takes_over_work_a_failed_run_left_applied(
    db_session: Session, project: Project, world: Any
) -> None:
    """A run that died without handing back its branch: the next merge continues it."""

    fixture, state = world
    before_main = state()
    first = claim_merge(db_session, fixture)
    with pytest.raises(_Stopped):
        run_merge(
            db_session,
            fixture,
            run=first,
            checkpoint=_stopper(db_session, first, (2, 1), before_main, state),
        )
    db_session.rollback()
    # Terminal without the release that would restore the branch.
    db_session.execute(
        text("UPDATE project_branch_merge_runs SET status = 'failed' WHERE id = :id"),
        {"id": first.id},
    )
    db_session.commit()
    run_merge(db_session, fixture)
    db_session.refresh(first)
    assert first.report["layered"]["restored"] is True
    golden = layered_golden(GOLDEN)
    after = state()
    for table in sorted(set(golden) | set(after)):
        assert after.get(table) == golden.get(table), table


# Batches of one row: stops in the working copies, mid rebase undo, the
# ledger, the facts and the residual branch.
@pytest.mark.parametrize("stops_after", [1, 4, 6, 9, 12])
@pytest.mark.parametrize("finish", ["release", "rerun", "new_merge"])
def test_an_interrupted_restore_resumes_to_the_same_branch(
    db_session: Session, project: Project, world: Any, stops_after: int, finish: str
) -> None:
    """Handing the branch back commits per batch; a restore that stops finishes later."""

    fixture, state = world
    before_rows = _branch_rows(db_session, project)
    before_main = state()
    run = claim_merge(db_session, fixture)
    with pytest.raises(_Stopped):
        run_merge(
            db_session,
            fixture,
            run=run,
            checkpoint=_stopper(db_session, run, (len(STAGES), 1), before_main, state),
        )
    db_session.rollback()
    db_session.refresh(run)
    calls = 0

    def commit_then_stop() -> None:
        nonlocal calls
        db_session.commit()
        calls += 1
        if calls == stops_after:
            raise _Stopped("the restore stopped")

    with pytest.raises(_Stopped):
        restore_unfinished_merge(db_session, run, commit_then_stop)
    db_session.rollback()
    db_session.refresh(run)
    assert run.report["layered"]["restoring"] is True
    assert state() == before_main

    if finish == "new_merge":
        db_session.execute(
            text("UPDATE project_branch_merge_runs SET status = 'failed' WHERE id = :id"),
            {"id": run.id},
        )
        db_session.commit()
        run_merge(db_session, fixture)
        db_session.refresh(run)
        assert run.report["layered"]["restored"] is True
        golden = layered_golden(GOLDEN)
        after = state()
        for table in sorted(set(golden) | set(after)):
            assert after.get(table) == golden.get(table), table
        return
    if finish == "rerun":
        with pytest.raises(ValueError, match="handed back"):
            run_merge(db_session, fixture, run=run)
        db_session.rollback()
        db_session.refresh(run)
        assert run.report["layered"]["restored"] is True
    fail_branch_run(db_session, run=run, lease_token=run.lease_token, message="failed")
    db_session.expire_all()
    assert db_session.get(ProjectBranch, fixture.branch.id).status == "active"
    assert _branch_rows(db_session, project) == before_rows
    assert state() == before_main
    assert not db_session.execute(
        text(
            "SELECT id FROM project_branches WHERE project_id = :project "
            "AND purpose = 'merge_residual'"
        ),
        {"project": project.id},
    ).all()


def test_cancelling_an_unclaimed_run_leaves_the_restore_to_a_worker(
    db_session: Session, project: Project, world: Any
) -> None:
    fixture, state = world
    before_main = state()
    run = claim_merge(db_session, fixture)
    with pytest.raises(_Stopped):
        run_merge(
            db_session,
            fixture,
            run=run,
            checkpoint=_stopper(db_session, run, (2, 1), before_main, state),
        )
    db_session.rollback()
    # The worker was interrupted and the run handed back to the queue.
    db_session.execute(
        text(
            "UPDATE project_branch_merge_runs SET lease_token = NULL, status = 'queued' "
            "WHERE id = :id"
        ),
        {"id": run.id},
    )
    db_session.commit()
    db_session.refresh(run)
    request_branch_run_cancel(db_session, run=run)
    db_session.commit()
    db_session.refresh(run)
    assert (run.status, run.stage, run.cancel_requested) == ("queued", "cancelling", True)
    assert db_session.get(ProjectBranch, fixture.branch.id).status == "merging"
    assert run.report["layered"]["restored"] is False
