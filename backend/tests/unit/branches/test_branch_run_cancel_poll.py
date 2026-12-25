"""Branch runs read their cancel flag at most once per poll interval."""

from __future__ import annotations

from backend.core.jobs.cancel_poll import CancelPoll


def test_reads_once_per_interval_and_remembers_a_cancel() -> None:
    now = [0.0]
    answers = iter([False, False, True])
    reads: list[float] = []

    def read() -> bool:
        reads.append(now[0])
        return next(answers)

    poll = CancelPoll(read, interval=2.0, clock=lambda: now[0])

    assert poll() is False  # first call always reads
    for step in (0.5, 1.0, 1.9):
        now[0] = step
        assert poll() is False  # within the interval: no database read
    now[0] = 2.0
    assert poll() is False
    now[0] = 4.5
    assert poll() is True
    now[0] = 4.6
    assert poll() is True  # a cancel is never forgotten, and costs no read
    assert reads == [0.0, 2.0, 4.5]


def test_stage_column_length_matches_the_model() -> None:
    from backend.models.project_branches import ProjectBranchMergeRun
    from backend.workers.project_branches import STAGE_COLUMN_LENGTH

    column = ProjectBranchMergeRun.__table__.c.stage  # type: ignore[attr-defined]
    assert column.type.length == STAGE_COLUMN_LENGTH


def test_layered_stage_names_fit_after_truncation() -> None:
    import inspect

    import backend.workers.project_branches as worker

    source = inspect.getsource(worker)
    assert "stage=stage[:STAGE_COLUMN_LENGTH]" in source
