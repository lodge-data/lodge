"""The Main compaction run: scheduler admission, worker body, pacing, pauses, cancel, metrics."""

from __future__ import annotations

import io
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from itertools import cycle
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.config import settings
from backend.core.observability.main_compaction_collector import _add_row
from backend.core.runtime import (
    FAILURE_DEADLINE_EXCEEDED,
    Claimed,
    Refused,
    sweep_run_kind,
)
from backend.models.project_main_members import ProjectMainCompactionRun, ProjectMainMember
from backend.models.projects.projects import Project
from backend.modules.project_branches.adoption_triggers import install_adoption_triggers
from backend.modules.project_branches.compaction_pacing import PressureReading, PressureSampler
from backend.modules.project_branches.compaction_run_kind import COMPACTION_RUN_KIND
from backend.modules.project_branches.compaction_runs import (
    BLOCKED_BEHIND_RUN,
    claim_compaction_run,
    enqueue_compaction_run,
    enqueue_next_compaction,
    request_compaction_cancel,
    start_compaction_run,
)
from backend.modules.project_branches.foreign_target_triggers import (
    install_foreign_target_triggers,
)
from backend.scripts.repairs import repair_merged_branch_history as repair
from backend.tests.support.branch_worker import branch_worker_scope
from backend.tests.support.fake_clock import FakeClock
from backend.tests.support.layered_merge_fixture import (
    build_layered_merge_fixture,
    run_layered_merge,
)
from backend.tests.support.main_compaction import reset_batch_settings
from backend.tests.support.owner_privileges import schema_owner
from backend.workers.main_compaction import _record_failure, execute_compaction_run

pytestmark = pytest.mark.integration


class FakeLease:
    def check(self) -> None:
        pass

    def prepare_terminalization(self) -> None:
        pass


@pytest.fixture
def merged(db_session: Session, project: Project) -> Any:
    with schema_owner(db_session):
        install_foreign_target_triggers(db_session)
    with schema_owner(db_session):
        install_adoption_triggers(db_session)
    fixture = build_layered_merge_fixture(db_session, project)
    run_layered_merge(db_session, fixture)
    return fixture


def _claimed(session: Session) -> tuple[ProjectMainCompactionRun, Any]:
    run = enqueue_next_compaction(session)
    assert run is not None
    session.commit()
    claim = claim_compaction_run(session, run_id=run.id)
    assert isinstance(claim, Claimed)
    start_compaction_run(session, run_id=run.id, lease_token=claim.lease_token)
    session.commit()
    return run, claim.lease_token


IDLE = PressureReading(io_waiting=0, active=0, blks_read_per_second=0.0, probe_ms=1.0)


def _execute(session: Session, run: ProjectMainCompactionRun, token: Any, **pacing: Any) -> str:
    @contextmanager
    def same_session() -> Iterator[Session]:
        yield session

    try:
        return execute_compaction_run(
            run_id=run.id,
            lease=FakeLease(),  # type: ignore[arg-type]
            lease_token=token,
            session_factory=same_session,
            progress_factory=same_session,
            **({"sleep": lambda _seconds: None, "read_pressure": lambda: IDLE} | pacing),
        )
    finally:
        reset_batch_settings(session)


def test_scheduler_admits_one_run_at_a_time(db_session: Session, merged: Any) -> None:
    first = enqueue_next_compaction(db_session)
    assert first is not None and first.branch_id == merged.branch.id
    assert enqueue_next_compaction(db_session) is None
    assert enqueue_compaction_run(db_session, branch_id=merged.branch.id).id == first.id
    db_session.commit()
    claim = claim_compaction_run(db_session, run_id=first.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    # A second run for the same database is refused while the first holds a lease.
    second = ProjectMainCompactionRun(
        tenant_id=first.tenant_id, branch_id=first.branch_id, project_id=first.project_id
    )
    db_session.add(second)
    db_session.commit()
    refused = claim_compaction_run(db_session, run_id=second.id)
    assert isinstance(refused, Refused) and refused.reason == BLOCKED_BEHIND_RUN


def test_the_worker_compacts_the_member_and_publishes_progress(
    db_session: Session, merged: Any
) -> None:
    run, token = _claimed(db_session)
    assert _execute(db_session, run, token) == "compacted"
    db_session.expire_all()
    done = db_session.get(ProjectMainCompactionRun, run.id)
    assert done.status == "completed" and done.stage == "compacted"
    progress = done.progress
    assert progress["rows_remaining"] == 0
    assert progress["rows_relabelled"] == done.work_units_done > 0
    assert progress["tables"]["entities"]["relabelled"] > 0
    assert progress["stage_timings"]["seconds"]
    assert db_session.get(ProjectMainMember, merged.branch.id).state == "compacted"
    # A compacted member is never queued again.
    assert enqueue_next_compaction(db_session) is None

    rows: dict[str, list] = {}

    class Gauge:
        def __init__(self, name: str) -> None:
            self.name = name

        def add_metric(self, labels: list[str], value: float) -> None:
            rows.setdefault(self.name, []).append((labels, value))

    _add_row(
        {
            "run": str(run.id),
            "member": str(run.branch_id),
            "status": done.status,
            "progress": progress,
        },
        Gauge("rows"),  # type: ignore[arg-type]
        {"rows_per_second": Gauge("rate"), "eta_seconds": Gauge("eta")},  # type: ignore[dict-item]
        Gauge("stages"),  # type: ignore[arg-type]
        {name: Gauge(name) for name in ("iops", "batch_rows", "pressure", "reasons")},  # type: ignore[misc]
    )
    assert ([str(run.id), str(run.branch_id), "entities", "remaining"], 0.0) in rows["rows"]
    assert rows["rate"] and rows["eta"] and rows["stages"]
    assert ([str(run.id), str(run.branch_id), "ceiling"], 230.0) in rows["iops"]
    assert rows["batch_rows"] and rows["pressure"]


def test_a_duplicate_key_pauses_the_member_until_an_operator_queues_it(
    db_session: Session, merged: Any
) -> None:
    with schema_owner(db_session):
        # Deferred checks of the setup rows run now; ALTER refuses while they wait.
        db_session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        db_session.execute(text("ALTER TABLE entity_profiles DISABLE TRIGGER USER"))
    db_session.execute(
        text(
            "INSERT INTO entity_profiles SELECT (jsonb_populate_record(NULL::entity_profiles, "
            "to_jsonb(profile) || jsonb_build_object('id', gen_random_uuid(), "
            "'project_branch_id', NULL))).* "
            "FROM entity_profiles profile WHERE project_branch_id = :member LIMIT 1"
        ),
        {"member": merged.branch.id},
    )
    with schema_owner(db_session):
        db_session.execute(text("ALTER TABLE entity_profiles ENABLE TRIGGER USER"))
    db_session.commit()
    run, token = _claimed(db_session)
    assert _execute(db_session, run, token) == "paused"
    db_session.expire_all()
    paused = db_session.get(ProjectMainCompactionRun, run.id)
    assert paused.status == "paused" and "entity_profiles" in paused.error
    assert db_session.get(ProjectMainMember, merged.branch.id).state == "member"
    # The tick leaves a paused member alone; an explicit enqueue resumes it.
    assert enqueue_next_compaction(db_session) is None
    assert enqueue_compaction_run(db_session, branch_id=merged.branch.id).status == "queued"


def test_cancelling_a_queued_run_ends_it(db_session: Session, merged: Any) -> None:
    run = enqueue_next_compaction(db_session)
    assert run is not None
    db_session.commit()
    request_compaction_cancel(db_session, run_id=run.id)
    db_session.commit()
    db_session.expire_all()
    assert db_session.get(ProjectMainCompactionRun, run.id).status == "cancelled"


def test_a_failed_member_waits_out_the_backoff(db_session: Session, merged: Any) -> None:
    run = enqueue_next_compaction(db_session)
    assert run is not None
    db_session.execute(
        text(
            "UPDATE project_main_compaction_runs SET status = 'failed', completed_at = now() "
            "WHERE id = :id"
        ),
        {"id": run.id},
    )
    assert enqueue_next_compaction(db_session) is None
    db_session.execute(
        text(
            "UPDATE project_main_compaction_runs "
            "SET completed_at = now() - interval '1 hour' WHERE id = :id"
        ),
        {"id": run.id},
    )
    retried = enqueue_next_compaction(db_session)
    assert retried is not None and retried.id != run.id


def _run_own_deadline_check(db_session: Session, run: Any, token: Any) -> None:
    """Exercise ``_record_failure`` the way ``guard_run`` calls it: the
    worker's own cooperative deadline arm, not the recovery sweep backstop.
    """

    import backend.workers.runtime as worker_runtime

    @contextmanager
    def same_session() -> Iterator[Session]:
        yield db_session

    original_get_session = worker_runtime.get_session
    worker_runtime.get_session = same_session
    try:
        _record_failure(
            run_id=run.id,
            lease_token=token,
            message="project_main_compaction run exceeded its 6:00:00 budget",
            failure_kind=FAILURE_DEADLINE_EXCEEDED,
        )
    finally:
        worker_runtime.get_session = original_get_session


def test_the_sweep_continues_a_deadline_breach_that_made_progress(
    db_session: Session, merged: Any
) -> None:
    """Heavy pacing means a 6h slice relabels a small
    fraction of a huge member. That is cleanup finishing late, not a
    failure (Main does not depend on compaction), so the sweep
    must not fail the run, and the next tick must admit a new slice for the
    same member at once -- no FAILURE_BACKOFF, because the run never failed.

    ``work_units_done`` is cumulative for the member across every past run
    (seeded from the cursors), so this member already carried 1,000,000 rows
    in from earlier slices before this run did its own 500.
    ``work_units_done_at_start`` pins that carried-over baseline, exactly as
    the worker's own first progress write of a run does.
    """

    run, token = _claimed(db_session)
    db_session.execute(
        text(
            "UPDATE project_main_compaction_runs SET deadline_at = now() - interval '1 minute', "
            "work_units_done_at_start = 1000000, work_units_done = 1000500, "
            "work_units_total = 157497859 WHERE id = :id"
        ),
        {"id": run.id},
    )
    db_session.commit()

    outcome = sweep_run_kind(db_session, COMPACTION_RUN_KIND)
    assert outcome.deadline_continued == 1
    assert outcome.deadline_failures == 0

    db_session.expire_all()
    continued = db_session.get(ProjectMainCompactionRun, run.id)
    assert continued.status == "completed"
    assert continued.stage == "incomplete"
    assert continued.failure_kind is None
    assert continued.error is not None and "work continues" in continued.error
    # A member with unfinished work is never a compaction failure.
    assert db_session.get(ProjectMainMember, merged.branch.id).state == "member"

    # No backoff: the very next tick admits a new slice for this member.
    resumed = enqueue_next_compaction(db_session)
    assert resumed is not None and resumed.branch_id == merged.branch.id and resumed.id != run.id


def test_the_sweep_still_fails_a_deadline_breach_with_only_carried_over_progress(
    db_session: Session, merged: Any
) -> None:
    """A stuck worker (zero rows relabelled THIS run's 6h, all 1,000,000
    carried in from earlier slices) is a real incident and must still alert
    as ``deadline_exceeded``, backoff included, even though compaction's
    deadline policy otherwise continues on progress.

    This is exactly the bug a cumulative ``work_units_done`` alone would
    hide: every run after the member's first successful slice would read
    ``work_units_done > 0`` forever, so a stuck run would never fail again.
    """

    run, token = _claimed(db_session)
    db_session.execute(
        text(
            "UPDATE project_main_compaction_runs SET deadline_at = now() - interval '1 minute', "
            "work_units_done_at_start = 1000000, work_units_done = 1000000 WHERE id = :id"
        ),
        {"id": run.id},
    )
    db_session.commit()

    outcome = sweep_run_kind(db_session, COMPACTION_RUN_KIND)
    assert outcome.deadline_continued == 0
    assert outcome.deadline_failures == 1

    db_session.expire_all()
    failed = db_session.get(ProjectMainCompactionRun, run.id)
    assert failed.status == "failed"
    assert failed.failure_kind == FAILURE_DEADLINE_EXCEEDED

    # A real failure still backs off: the tick will not immediately retry it.
    assert enqueue_next_compaction(db_session) is None


def test_the_worker_own_deadline_check_continues_instead_of_failing_with_progress(
    db_session: Session, merged: Any
) -> None:
    """``_record_failure`` is what ``guard_run`` calls when the worker's own
    heartbeat thread observes the deadline mid-run (the cooperative path, as
    opposed to the recovery sweep's backstop); it must agree with the sweep,
    including netting out the carried-over baseline.
    """

    run, token = _claimed(db_session)
    db_session.execute(
        text(
            "UPDATE project_main_compaction_runs SET work_units_done_at_start = 1000000, "
            "work_units_done = 1000500, "
            "progress = '{\"rows_relabelled\": 1000500}'::jsonb WHERE id = :id"
        ),
        {"id": run.id},
    )
    db_session.commit()

    _run_own_deadline_check(db_session, run, token)

    db_session.expire_all()
    continued = db_session.get(ProjectMainCompactionRun, run.id)
    assert continued.status == "completed"
    assert continued.stage == "incomplete"
    assert continued.failure_kind is None


def test_the_worker_own_deadline_check_still_fails_with_only_carried_over_progress(
    db_session: Session, merged: Any
) -> None:
    """The worker's cooperative deadline path must not be fooled by the
    cumulative counter either: zero rows relabelled this run, 1,000,000
    carried in, still fails.
    """

    run, token = _claimed(db_session)
    db_session.execute(
        text(
            "UPDATE project_main_compaction_runs SET work_units_done_at_start = 1000000, "
            "work_units_done = 1000000, "
            "progress = '{\"rows_relabelled\": 1000000}'::jsonb WHERE id = :id"
        ),
        {"id": run.id},
    )
    db_session.commit()

    _run_own_deadline_check(db_session, run, token)

    db_session.expire_all()
    failed = db_session.get(ProjectMainCompactionRun, run.id)
    assert failed.status == "failed"
    assert failed.failure_kind == FAILURE_DEADLINE_EXCEEDED


def _note(session: Session, merged: Any, asset_id: Any, body: str) -> Any:
    """An asset note left with the member, as a merge before notes merged left it.

    Written as the schema owner: such rows predate the rule that a note's
    writer must be able to read its asset.
    """

    with schema_owner(session):
        return session.execute(
            text(
                "INSERT INTO asset_notes (id, tenant_id, project_id, project_branch_id, "
                "asset_kind, asset_id, body, version, created_at, updated_at) VALUES "
                "(gen_random_uuid(), :tenant, :project, :member, 'entity', :asset, :body, 1, "
                "now(), now()) RETURNING id"
            ),
            {
                "tenant": merged.project.tenant_id,
                "project": merged.project.id,
                "member": merged.branch.id,
                "asset": asset_id,
                "body": body,
            },
        ).scalar_one()


def _note_label(session: Session, note_id: Any) -> Any:
    return session.execute(
        text("SELECT coalesce(project_branch_id::text, 'main') FROM asset_notes WHERE id = :id"),
        {"id": note_id},
    ).scalar_one_or_none()


@pytest.fixture
def compaction_worker(db_session: Session, merged: Any) -> Iterator[None]:
    """The compaction worker's system scope, which reads every member note."""
    with branch_worker_scope(db_session):
        yield


@pytest.mark.usefixtures("compaction_worker")
def test_unpromoted_history_pauses_the_member_until_the_repair_runs(
    db_session: Session, merged: Any
) -> None:
    main_entity = db_session.execute(
        text(
            "SELECT id FROM entities WHERE project_id = :project AND project_branch_id IS NULL "
            "LIMIT 1"
        ),
        {"project": merged.project.id},
    ).scalar_one()
    promotable = _note(db_session, merged, main_entity, "reviewed on the branch")
    # Of an asset Main cannot see: a merge leaves it with the branch, so the
    # guard must not wait for it and the purge parks it on the residual branch.
    stranded = _note(db_session, merged, uuid.uuid4(), "of nothing Main has")
    db_session.commit()

    run, token = _claimed(db_session)
    assert _execute(db_session, run, token) == "paused"
    db_session.expire_all()
    paused = db_session.get(ProjectMainCompactionRun, run.id)
    assert paused.status == "paused"
    assert "unpromoted history rows remain: asset_notes 1" in paused.error
    assert "repair_merged_branch_history" in paused.error
    assert db_session.get(ProjectMainMember, merged.branch.id).state == "member"
    assert _note_label(db_session, promotable) == str(merged.branch.id)
    assert enqueue_next_compaction(db_session) is None

    # The fixture leaves its merge run open: the repair waits for it.
    with pytest.raises(SystemExit, match="1 branch run"):
        repair.run_repair(db_session, merged.branch.id, batch_size=100, apply=True)
    db_session.rollback()
    db_session.execute(
        text(
            "UPDATE project_branch_merge_runs SET status = 'succeeded', completed_at = now() "
            "WHERE project_id = :project AND status = 'running'"
        ),
        {"project": merged.project.id},
    )
    db_session.commit()
    summary = repair.run_repair(
        db_session, merged.branch.id, batch_size=100, apply=True, out=io.StringIO()
    )
    assert summary["promoted"] == {"asset_notes": 1} and summary["pending"] == {}
    run = enqueue_compaction_run(db_session, branch_id=merged.branch.id)
    db_session.commit()
    claim = claim_compaction_run(db_session, run_id=run.id)
    assert isinstance(claim, Claimed)
    start_compaction_run(db_session, run_id=run.id, lease_token=claim.lease_token)
    db_session.commit()
    assert _execute(db_session, run, claim.lease_token) == "compacted"
    db_session.expire_all()
    member = db_session.get(ProjectMainMember, merged.branch.id)
    assert member.state == "compacted"
    assert _note_label(db_session, promotable) == "main"
    assert _note_label(db_session, stranded) == str(member.residual_branch_id)


def test_a_paced_run_completes_under_pressure_inside_its_ceiling(
    db_session: Session, merged: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "main_compaction_batch_rows", 3)
    # A 10 IOPS ceiling: every batch then waits on it long enough to be re-read.
    monkeypatch.setattr(settings, "main_compaction_provisioned_iops", 100)
    monkeypatch.setattr(settings, "main_compaction_iops_share", 0.1)
    monkeypatch.setattr(settings, "main_compaction_quiet_hours", "")
    busy = PressureReading(io_waiting=1, active=2, blks_read_per_second=10.0, probe_ms=2.0)
    heavy = PressureReading(io_waiting=0, active=40, blks_read_per_second=10.0, probe_ms=2.0)
    readings = cycle([IDLE, busy, heavy, IDLE, None, IDLE])
    clock = FakeClock()
    run, token = _claimed(db_session)
    started = clock()
    outcome = _execute(
        db_session, run, token, clock=clock, sleep=clock.sleep, read_pressure=lambda: next(readings)
    )
    elapsed = clock() - started
    assert outcome == "compacted"
    db_session.expire_all()
    done = db_session.get(ProjectMainCompactionRun, run.id)
    assert done.status == "completed" and done.progress["rows_remaining"] == 0
    assert db_session.get(ProjectMainMember, merged.branch.id).state == "compacted"
    pacing = done.progress["pacing"]
    assert pacing["window"] == "day" and pacing["ceiling_iops"] == pytest.approx(10.0)
    assert pacing["samples"] > 1 and pacing["pauses"] >= 1
    assert {"io_waiting", "active"} <= set(pacing["throttled_seconds"])
    assert done.progress["throttled_seconds"] == pytest.approx(
        sum(pacing["throttled_seconds"].values()), abs=0.01
    )
    # The ceiling holds over the whole run, with the governor's one second of burst.
    assert 0 < pacing["estimated_ios"] <= pacing["ceiling_iops"] * (elapsed + 1.0)


def test_the_pressure_query_reads_the_server(db_session: Session) -> None:
    @contextmanager
    def same_session() -> Iterator[Session]:
        yield db_session

    sampler = PressureSampler(same_session)
    first = sampler()
    second = sampler()
    assert first is not None and second is not None
    assert first.io_waiting >= 0 and first.active >= first.io_waiting
    assert first.blks_read_per_second is None
    assert second.blks_read_per_second is not None and second.blks_read_per_second >= 0
