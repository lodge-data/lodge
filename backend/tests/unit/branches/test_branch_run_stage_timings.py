"""Branch run stage timings: worker attribution and the Prometheus collector."""

from __future__ import annotations

import threading
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.observability.branch_run_stage_collector import BranchRunStageCollector
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch, ProjectBranchMergeRun
from backend.models.projects.projects import Project
from backend.modules.project_branches.run_stage_timings import BranchRunStageTimer


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def test_time_since_the_previous_publish_belongs_to_the_published_stage() -> None:
    clock = _Clock()
    timer = BranchRunStageTimer(records=10, clock=clock)

    clock.now += 5
    timer.record_statement(1.5)
    timer.record_statement(0.5)
    with timer.section("checkpoint"):
        clock.now += 2
        timer.record_statement(0.25)
    clock.now += 3
    timer.publish("copying_commit", 40)

    clock.now += 4
    timer.record_statement(3.0)
    timer.publish("copying_commit", 70)

    clock.now += 1
    timer.publish("recording_commit", 70)
    timings = timer.snapshot()

    # 5 + 3 outside the checkpoint, then 4 more in the second batch.
    assert timings["seconds"] == {
        "checkpoint": 2.0,
        "copying_commit": 12.0,
        "recording_commit": 1.0,
    }
    assert timings["publishes"] == {
        "checkpoint": 1.0,
        "copying_commit": 2.0,
        "recording_commit": 1.0,
    }
    assert timings["records"] == {"copying_commit": 60.0}
    assert timings["db_seconds"] == {
        "checkpoint": 0.25,
        "copying_commit": 5.0,
        "recording_commit": 0.0,
    }
    assert timings["db_calls"] == {
        "checkpoint": 1.0,
        "copying_commit": 3.0,
        "recording_commit": 0.0,
    }
    assert timings["db_max_seconds"] == {
        "checkpoint": 0.25,
        "copying_commit": 3.0,
        "recording_commit": 0.0,
    }


def test_a_reclaimed_attempt_continues_the_previous_attempts_totals() -> None:
    clock = _Clock()
    prior = {"seconds": {"staging": 7.0, "bogus": "x"}, "records": {"staging": 3}, "junk": 1}
    timer = BranchRunStageTimer(prior, records=3, clock=clock)
    clock.now += 2
    timer.publish("staging", 5)

    timings = timer.snapshot()
    assert timings["seconds"] == {"staging": 9.0}
    assert timings["records"] == {"staging": 5.0}
    assert "junk" not in timings


def test_statements_are_timed_only_in_the_measuring_context(engine: Engine) -> None:
    timer = BranchRunStageTimer()
    other_thread_ran = threading.Event()

    def other_run() -> None:
        with Session(engine) as other:
            other.execute(text("SELECT 1"))
        other_thread_ran.set()

    with timer.measuring(engine):
        with Session(engine) as session:
            session.execute(text("SELECT pg_sleep(0.05)"))
            with timer.section("checkpoint"):
                session.execute(text("SELECT 1"))
            with pytest.raises(Exception):
                session.execute(text("SELECT missing_column FROM missing_table"))
        worker = threading.Thread(target=other_run)
        worker.start()
        worker.join()
    timer.publish("promoting_graph", 0)

    assert other_thread_ran.is_set()
    assert not event.contains(engine, "before_cursor_execute", timer._statement_started)
    timings = timer.snapshot()
    # The sleep and the failed statement; the other thread's SELECT is not ours.
    assert timings["db_calls"]["promoting_graph"] == 2.0
    assert timings["db_max_seconds"]["promoting_graph"] >= 0.05
    assert timings["db_seconds"]["promoting_graph"] >= 0.05
    assert timings["db_calls"]["checkpoint"] == 1.0


def test_collector_exports_a_seeded_run_and_drops_unbounded_stage_labels(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id, project_id=project.id, name="Timed branch", status="active"
    )
    run = ProjectBranchMergeRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        branch_id=branch.id,
        action="commit",
        status="running",
        stage="copying_commit",
        work_units_done=1234,
        started_at=utcnow(),
        progress={
            "completed": 1,
            "total": 3,
            "stage_timings": {
                "seconds": {"copying_commit": 12.5, "checkpoint": 0.5, "Bad-Label": 9},
                "db_seconds": {"copying_commit": 10.0},
                "db_calls": {"copying_commit": 40},
                "db_max_seconds": {"copying_commit": 4.0},
                "publishes": {"copying_commit": 3},
                "records": {"copying_commit": 1234, "x" * 65: 1},
            },
        },
    )
    db_session.add(branch)
    db_session.flush()
    db_session.add(run)
    db_session.flush()

    @contextmanager
    def connect():
        yield db_session.connection()

    monkeypatch.setattr("backend.app_database.engine", SimpleNamespace(connect=connect))
    families = {family.name: family for family in BranchRunStageCollector().collect()}

    def samples(name: str) -> dict[tuple[str, ...], float]:
        return {
            tuple(sample.labels.values()): sample.value
            for sample in families[name].samples
            if sample.labels["run"] == str(run.id)
        }

    run_id = str(run.id)
    assert samples("lodge_branch_run_stage_seconds") == {
        (run_id, "commit", "copying_commit"): 12.5,
        (run_id, "commit", "checkpoint"): 0.5,
    }
    assert samples("lodge_branch_run_stage_db_seconds") == {
        (run_id, "commit", "copying_commit"): 10.0
    }
    assert samples("lodge_branch_run_stage_db_calls") == {
        (run_id, "commit", "copying_commit"): 40.0
    }
    assert samples("lodge_branch_run_stage_db_max_seconds") == {
        (run_id, "commit", "copying_commit"): 4.0
    }
    assert samples("lodge_branch_run_stage_publishes") == {
        (run_id, "commit", "copying_commit"): 3.0
    }
    assert samples("lodge_branch_run_stage_records") == {
        (run_id, "commit", "copying_commit"): 1234.0
    }
    assert samples("lodge_branch_run_records_done") == {
        (run_id, "commit", "copying_commit"): 1234.0
    }
    kinds = {labels[3] for labels in samples("lodge_branch_run_timestamp_seconds")}
    assert {"created", "started"} <= kinds
    assert all(labels[2] == "running" for labels in samples("lodge_branch_run_timestamp_seconds"))


def test_collector_scrape_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken():
        raise RuntimeError("database unavailable")

    monkeypatch.setattr("backend.app_database.engine", SimpleNamespace(connect=broken))
    families = list(BranchRunStageCollector().collect())
    assert families
    assert all(not family.samples for family in families)


def test_collector_exports_a_merge_verification(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id, project_id=project.id, name="Verified branch", status="merged"
    )
    run = ProjectBranchMergeRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        branch_id=branch.id,
        action="merge",
        status="running",
        stage="layered_verify_main",
        report={
            "verification": {
                "status": "differences",
                "difference_count": 3,
                "references": {"problems": ["entity_relationships.to_entity_id -> entities"]},
                "seconds": {"branch_capture": 1.5, "main_capture": 2.0, "Bad-Label": 1},
            }
        },
    )
    db_session.add(branch)
    db_session.flush()
    db_session.add(run)
    db_session.flush()

    @contextmanager
    def connect():
        yield db_session.connection()

    monkeypatch.setattr("backend.app_database.engine", SimpleNamespace(connect=connect))
    families = {family.name: family for family in BranchRunStageCollector().collect()}

    def samples(name: str) -> dict[tuple[str, ...], float]:
        return {
            tuple(sample.labels.values()): sample.value
            for sample in families[name].samples
            if sample.labels["run"] == str(run.id)
        }

    run_id = str(run.id)
    assert samples("lodge_branch_merge_verification_differences") == {(run_id, "differences"): 4.0}
    assert samples("lodge_branch_merge_verification_seconds") == {
        (run_id, "branch_capture"): 1.5,
        (run_id, "main_capture"): 2.0,
    }
