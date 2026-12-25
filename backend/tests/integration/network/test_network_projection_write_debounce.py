"""Write-driven graph refreshes batch into one rebuild without starving it."""

from datetime import datetime, timedelta, timezone

import pytest

from backend.models.assets.graph_executions import AssetGraphExecutionStatus
from backend.modules.asset_graph.assets.network_graph_projection import (
    READER_REARM_ATTEMPTS,
    READER_REQUEUE_AFTER_DEAD_LETTER,
    WRITE_DEBOUNCE,
    WRITE_DEBOUNCE_CAP,
    enqueue_network_projection_recompute,
)
from backend.modules.asset_graph.dispatch.execution_freshness import aware_datetime
from backend.modules.asset_graph.dispatch.status import DEFAULT_MAX_ATTEMPTS, next_retry_rows

pytestmark = pytest.mark.integration

#: Slack for wall-clock time spent between the call and the assertion.
_SLACK = timedelta(seconds=5)


@pytest.fixture
def drains(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "backend.workers.asset_graph.enqueue_asset_graph_drain",
        lambda *a, **kw: calls.append(kw.get("delay_ms")),
    )
    return calls


def _now():
    return datetime.now(timezone.utc)


def _write(session, project, **kwargs):
    row = enqueue_network_projection_recompute(
        session, project=project, source="property_writeback", **kwargs
    )
    session.commit()
    session.refresh(row)
    return row


def _close_to(value, expected):
    return abs(aware_datetime(value) - expected) <= _SLACK


def test_a_write_holds_the_rebuild_for_the_debounce_window(db_session, project, drains):
    before = _now()
    row = _write(db_session, project)
    assert row.status == AssetGraphExecutionStatus.QUEUED
    assert _close_to(row.debounce_started_at, before)
    assert _close_to(row.next_attempt_at, before + WRITE_DEBOUNCE)
    # The worker is woken when the window closes, not now.
    delays = [delay for delay in drains if delay is not None]
    assert delays and max(delays) >= (WRITE_DEBOUNCE - _SLACK).total_seconds() * 1000
    assert next_retry_rows(db_session, now=_now(), limit=10) == []
    claimed = next_retry_rows(db_session, now=_now() + WRITE_DEBOUNCE + _SLACK, limit=10)
    assert [item.id for item in claimed] == [row.id]


def test_the_first_write_sends_one_timed_wake(db_session, project, drains):
    _write(db_session, project)
    assert len(drains) == 1
    assert drains[0] >= (WRITE_DEBOUNCE - _SLACK).total_seconds() * 1000


def test_writes_within_a_step_leave_the_row_and_send_nothing(db_session, project, drains):
    first = _write(db_session, project)
    due = aware_datetime(first.next_attempt_at)
    sent = len(drains)
    second = _write(db_session, project)
    assert aware_datetime(second.next_attempt_at) == due
    assert len(drains) == sent


def test_later_writes_push_the_window_but_keep_its_anchor(db_session, project, drains):
    first = _write(db_session, project)
    anchor = aware_datetime(first.debounce_started_at)
    first.next_attempt_at = anchor + timedelta(seconds=2)
    db_session.add(first)
    db_session.commit()
    second = _write(db_session, project)
    assert second.id == first.id
    assert aware_datetime(second.debounce_started_at) == anchor
    assert _close_to(second.next_attempt_at, _now() + WRITE_DEBOUNCE)


@pytest.mark.parametrize("anchor_age", [timedelta(seconds=55), timedelta(seconds=90)])
def test_a_stream_of_writes_never_holds_the_rebuild_past_the_cap(
    db_session, project, drains, anchor_age
):
    row = _write(db_session, project)
    anchor = _now() - anchor_age
    row.debounce_started_at = anchor
    db_session.add(row)
    db_session.commit()
    pushed = _write(db_session, project)
    assert aware_datetime(pushed.debounce_started_at) == anchor
    assert aware_datetime(pushed.next_attempt_at) == anchor + WRITE_DEBOUNCE_CAP
    if anchor_age > WRITE_DEBOUNCE_CAP:
        # Past the cap the rebuild is due now, whatever writes keep arriving.
        claimed = next_retry_rows(db_session, now=_now(), limit=10)
        assert [item.id for item in claimed] == [row.id]


def test_an_anchor_from_an_earlier_run_starts_a_new_window(db_session, project, drains):
    row = _write(db_session, project)
    old_anchor = _now() - timedelta(minutes=10)
    row.debounce_started_at = old_anchor
    # The earlier cycle's run failed and was requeued with retry backoff.
    row.last_started_at = old_anchor + timedelta(minutes=1)
    row.attempts = 1
    row.next_attempt_at = _now() + timedelta(minutes=5)
    db_session.add(row)
    db_session.commit()
    before = _now()
    pushed = _write(db_session, project)
    assert _close_to(pushed.debounce_started_at, before)
    assert _close_to(pushed.next_attempt_at, before + WRITE_DEBOUNCE)


def test_a_reader_poll_leaves_a_queued_rebuild_alone(db_session, project, drains):
    row = _write(db_session, project)
    due = aware_datetime(row.next_attempt_at)
    anchor = aware_datetime(row.debounce_started_at)
    polled = enqueue_network_projection_recompute(
        db_session, project=project, source="network_graph_stats", reader_poll=True
    )
    db_session.commit()
    db_session.refresh(polled)
    assert polled.id == row.id
    assert aware_datetime(polled.next_attempt_at) == due
    assert aware_datetime(polled.debounce_started_at) == anchor


def test_a_reader_poll_of_a_held_back_rebuild_wakes_nobody(db_session, project, drains):
    _write(db_session, project)
    sent = len(drains)
    _poll(db_session, project)
    assert len(drains) == sent


def test_a_reader_poll_of_an_overdue_rebuild_wakes_a_worker(db_session, project, drains):
    row = _write(db_session, project)
    row.next_attempt_at = _now() - timedelta(seconds=1)
    db_session.add(row)
    db_session.commit()
    sent = len(drains)
    _poll(db_session, project)
    # An immediate wake: no delay.
    assert [delay or 0 for delay in drains[sent:]] == [0]


def test_a_reader_request_is_never_debounced(db_session, project, drains):
    before = _now()
    row = enqueue_network_projection_recompute(
        db_session, project=project, source="network_graph_stats", reader_poll=True
    )
    db_session.commit()
    db_session.refresh(row)
    assert row.debounce_started_at is None
    assert aware_datetime(row.next_attempt_at) <= before + _SLACK
    requested = aware_datetime(row.next_attempt_at)
    # A pane waiting on a stale projection is not delayed by writes: they
    # coalesce into the run it asked for.
    for _ in range(3):
        held = _write(db_session, project)
        assert held.id == row.id
        assert aware_datetime(held.next_attempt_at) == requested
        assert held.debounce_started_at is None
    assert [item.id for item in next_retry_rows(db_session, now=_now(), limit=10)] == [row.id]


def test_a_write_pulls_a_far_retry_forward_into_a_window(db_session, project, drains):
    row = _write(db_session, project, immediate=True)
    row.attempts = 1
    row.next_attempt_at = _now() + timedelta(minutes=5)
    db_session.add(row)
    db_session.commit()
    pushed = _write(db_session, project)
    assert _close_to(pushed.next_attempt_at, _now() + WRITE_DEBOUNCE)
    assert pushed.debounce_started_at is not None


def test_an_operator_recompute_pulls_a_debounced_rebuild_forward(db_session, project, drains):
    row = _write(db_session, project)
    assert aware_datetime(row.next_attempt_at) > _now()
    forced = _write(db_session, project, immediate=True)
    assert forced.id == row.id
    assert aware_datetime(forced.next_attempt_at) <= _now()
    assert forced.debounce_started_at is None
    assert [item.id for item in next_retry_rows(db_session, now=_now(), limit=10)] == [row.id]
    after = _write(db_session, project)
    assert aware_datetime(after.next_attempt_at) == aware_datetime(forced.next_attempt_at)


def test_an_operator_recompute_keeps_an_earlier_due_time(db_session, project, drains):
    row = _write(db_session, project, immediate=True)
    earlier = _now() - timedelta(minutes=5)
    row.next_attempt_at = earlier
    db_session.add(row)
    db_session.commit()
    again = _write(db_session, project, immediate=True)
    assert aware_datetime(again.next_attempt_at) == earlier


def test_a_write_during_a_build_is_remembered_for_one_rerun(db_session, project, drains):
    row = _write(db_session, project)
    started = _now()
    row.status = AssetGraphExecutionStatus.RUNNING
    row.last_started_at = started
    row.next_attempt_at = started
    db_session.add(row)
    db_session.commit()
    event_at = _now()
    during = _write(db_session, project, trigger_event_at=event_at)
    assert during.status == AssetGraphExecutionStatus.RUNNING
    assert aware_datetime(during.pending_trigger_event_at) == event_at
    assert aware_datetime(during.next_attempt_at) == started


def test_a_reader_during_a_build_records_no_rerun(db_session, project, drains):
    row = _write(db_session, project)
    row.status = AssetGraphExecutionStatus.RUNNING
    row.last_started_at = _now()
    db_session.add(row)
    db_session.commit()
    enqueue_network_projection_recompute(
        db_session, project=project, source="network_graph_stats", reader_poll=True
    )
    db_session.commit()
    db_session.refresh(row)
    assert row.pending_trigger_event_at is None


def _dead_letter(session, row, *, failed_ago):
    failed_at = _now() - failed_ago
    row.status = AssetGraphExecutionStatus.DEAD_LETTER
    row.attempts = row.max_attempts
    row.last_started_at = failed_at - timedelta(seconds=30)
    row.last_finished_at = failed_at
    row.dead_lettered_at = failed_at
    row.last_error = "projection build failed"
    session.add(row)
    session.commit()


def _poll(session, project):
    row = enqueue_network_projection_recompute(
        session, project=project, source="network_graph_stats", reader_poll=True
    )
    session.commit()
    session.refresh(row)
    return row


def test_a_pane_leaves_a_fresh_dead_letter_alone(db_session, project, drains):
    row = _write(db_session, project, immediate=True)
    _dead_letter(db_session, row, failed_ago=READER_REQUEUE_AFTER_DEAD_LETTER / 2)
    polled = _poll(db_session, project)
    assert polled.id == row.id
    assert polled.status == AssetGraphExecutionStatus.DEAD_LETTER
    assert polled.attempts == polled.max_attempts
    assert next_retry_rows(db_session, now=_now(), limit=10) == []


def test_a_pane_revives_a_dead_letter_after_the_backoff(db_session, project, drains):
    row = _write(db_session, project, immediate=True)
    _dead_letter(
        db_session, row, failed_ago=READER_REQUEUE_AFTER_DEAD_LETTER + timedelta(seconds=30)
    )
    revived = _poll(db_session, project)
    assert revived.id == row.id
    assert revived.status == AssetGraphExecutionStatus.QUEUED
    assert revived.attempts == 0 and revived.dead_lettered_at is None
    # A pane asks for the rebuild now; it is not debounced like a write.
    assert revived.debounce_started_at is None
    assert [item.id for item in next_retry_rows(db_session, now=_now(), limit=10)] == [row.id]
    # Polling again while it is queued does not move it.
    due = aware_datetime(revived.next_attempt_at)
    assert aware_datetime(_poll(db_session, project).next_attempt_at) == due
    # A pane probes once; a failing rebuild does not spend a full budget per window.
    assert revived.max_attempts == READER_REARM_ATTEMPTS
    restored = _write(db_session, project)
    assert restored.max_attempts == READER_REARM_ATTEMPTS
    _dead_letter(db_session, restored, failed_ago=timedelta(seconds=1))
    assert _write(db_session, project).max_attempts == DEFAULT_MAX_ATTEMPTS


def test_a_dead_letter_without_a_failure_time_is_revived(db_session, project, drains):
    row = _write(db_session, project, immediate=True)
    row.status = AssetGraphExecutionStatus.DEAD_LETTER
    row.dead_lettered_at = None
    row.last_finished_at = None
    db_session.add(row)
    db_session.commit()
    assert _poll(db_session, project).status == AssetGraphExecutionStatus.QUEUED


def test_a_write_revives_a_fresh_dead_letter(db_session, project, drains):
    row = _write(db_session, project, immediate=True)
    _dead_letter(db_session, row, failed_ago=timedelta(seconds=10))
    revived = _write(db_session, project)
    assert revived.status == AssetGraphExecutionStatus.QUEUED
    assert revived.attempts == 0


def test_a_reader_poll_cannot_be_immediate(db_session, project, drains):
    with pytest.raises(ValueError):
        enqueue_network_projection_recompute(
            db_session,
            project=project,
            source="network_graph_stats",
            reader_poll=True,
            immediate=True,
        )
