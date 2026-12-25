"""The five arms of the actor envelope, pinned.

Each arm exists because of a specific production failure, and each has a
different correct behaviour -- record and re-raise, record and swallow, or
record nothing at all. Those distinctions are the whole point of the envelope,
so they are asserted individually rather than through a single happy path.
"""

from __future__ import annotations

import uuid

import pytest
from dramatiq.middleware import Interrupt

from backend.core.runtime.actor import guard_run
from backend.core.runtime.contract import FAILURE_DEADLINE_EXCEEDED, FAILURE_INTERRUPTED
from backend.core.runtime.heartbeat import RunDeadlineExceeded
from backend.core.runtime.lease import RunLeaseLost

RUN_ID = uuid.uuid4()
TOKEN = uuid.uuid4()


class _Cancelled(Exception):
    """Stands in for a subsystem's cooperative cancellation exception."""


class _Recorder:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def __call__(
        self,
        *,
        run_id: uuid.UUID,
        lease_token: uuid.UUID,
        message: str,
        failure_kind: str | None = None,
    ) -> None:
        self.calls.append(
            {
                "run_id": run_id,
                "lease_token": lease_token,
                "message": message,
                "failure_kind": failure_kind,
            }
        )


def _guard(work, recorder, **kwargs):
    return guard_run(
        run_id=RUN_ID,
        lease_token=TOKEN,
        label="test run",
        work=work,
        record_failure=recorder,
        **kwargs,
    )


def test_a_clean_run_records_nothing() -> None:
    recorder = _Recorder()
    _guard(lambda: None, recorder)
    assert recorder.calls == []


def test_a_lost_lease_records_nothing_at_all() -> None:
    """The one arm whose correct behaviour is to write nothing.

    Another worker owns the run. Terminalizing it here is the zombie write the
    fencing token exists to prevent, so this must not reach the recorder -- and
    must not re-raise either, since losing a lease is an ordinary outcome.
    """

    recorder = _Recorder()

    def work() -> None:
        raise RunLeaseLost("someone else owns this")

    _guard(work, recorder)
    assert recorder.calls == []


def test_a_deadline_records_its_own_failure_kind_and_is_swallowed() -> None:
    recorder = _Recorder()

    def work() -> None:
        raise RunDeadlineExceeded("ran past the ceiling")

    _guard(work, recorder)
    assert len(recorder.calls) == 1
    assert recorder.calls[0]["failure_kind"] == FAILURE_DEADLINE_EXCEEDED
    assert recorder.calls[0]["run_id"] == RUN_ID
    assert recorder.calls[0]["lease_token"] == TOKEN


def test_an_interrupt_is_recorded_then_re_raised() -> None:
    """dramatiq's Interrupt is a BaseException, which is the whole problem.

    A bare ``except Exception`` misses it, and the row is abandoned in running
    with error NULL -- wedged forever with no explanation. It must be recorded,
    and then re-raised so dramatiq's own shutdown handling is unchanged.
    """

    recorder = _Recorder()

    def work() -> None:
        raise Interrupt("time limit")

    with pytest.raises(Interrupt):
        _guard(work, recorder)
    assert len(recorder.calls) == 1
    assert recorder.calls[0]["failure_kind"] == FAILURE_INTERRUPTED


def test_an_interrupt_uses_durable_handoff_instead_of_terminal_failure() -> None:
    failure_recorder = _Recorder()
    interruption_recorder = _Recorder()

    def work() -> None:
        raise Interrupt("revision retirement")

    with pytest.raises(Interrupt):
        _guard(
            work,
            failure_recorder,
            record_interruption=interruption_recorder,
        )

    assert failure_recorder.calls == []
    assert len(interruption_recorder.calls) == 1
    assert interruption_recorder.calls[0]["failure_kind"] == FAILURE_INTERRUPTED


def test_an_interruption_recorder_failure_cannot_mask_the_interrupt() -> None:
    failure_recorder = _Recorder()

    def work() -> None:
        raise Interrupt("revision retirement")

    def failed_handoff(**_kwargs: object) -> None:
        raise RuntimeError("database unavailable")

    with pytest.raises(Interrupt, match="revision retirement"):
        _guard(
            work,
            failure_recorder,
            record_interruption=failed_handoff,
        )

    assert failure_recorder.calls == []


def test_an_ordinary_failure_is_recorded_then_re_raised() -> None:
    recorder = _Recorder()

    def work() -> None:
        raise ValueError("boom")

    with pytest.raises(ValueError):
        _guard(work, recorder)
    assert len(recorder.calls) == 1
    assert recorder.calls[0]["message"] == "boom"
    assert recorder.calls[0]["failure_kind"] is None


def test_cancellation_is_not_a_failure() -> None:
    recorder = _Recorder()
    cancelled: list[bool] = []

    def work() -> None:
        raise _Cancelled()

    _guard(
        work,
        recorder,
        cancelled_exception=_Cancelled,
        on_cancelled=lambda exc: cancelled.append(True),
    )
    assert cancelled == [True]
    assert recorder.calls == [], "an operator's cancellation must not be recorded as a failure"


def test_cancellation_is_matched_before_the_generic_arm() -> None:
    """Ordering guard: _Cancelled is an Exception, so a mis-ordered chain
    would record it as an ordinary failure and re-raise it."""

    recorder = _Recorder()
    seen: list[bool] = []
    _guard(
        lambda: (_ for _ in ()).throw(_Cancelled()),
        recorder,
        cancelled_exception=_Cancelled,
        on_cancelled=lambda exc: seen.append(True),
    )
    assert seen == [True]
    assert recorder.calls == []


def test_cancellation_never_calls_the_failure_formatter() -> None:
    recorder = _Recorder()

    def forbidden_formatter(_exc: Exception) -> str:
        raise AssertionError("cancellation reached the failure formatter")

    _guard(
        lambda: (_ for _ in ()).throw(_Cancelled()),
        recorder,
        cancelled_exception=_Cancelled,
        on_cancelled=lambda _exc: None,
        failure_message=forbidden_formatter,
    )
    assert recorder.calls == []


def test_a_subsystem_without_cancellation_treats_it_as_an_ordinary_failure() -> None:
    recorder = _Recorder()

    def work() -> None:
        raise _Cancelled()

    with pytest.raises(_Cancelled):
        _guard(work, recorder)
    assert len(recorder.calls) == 1


def test_half_configured_cancellation_is_refused() -> None:
    """Passing one of the pair is a programming error.

    Caught but not recorded leaves the run wedged; recorded but not caught
    never fires. Both are silent, so this raises at call time instead.
    """

    recorder = _Recorder()
    with pytest.raises(ValueError, match="must be passed together"):
        _guard(lambda: None, recorder, cancelled_exception=_Cancelled)
    with pytest.raises(ValueError, match="must be passed together"):
        _guard(lambda: None, recorder, on_cancelled=lambda exc: None)


def test_a_caller_can_ask_for_the_deadline_to_propagate() -> None:
    """The branch merge worker wants the traceback; the other two do not.

    Both are defensible, so the choice is declared rather than hand-copied --
    but the row must be written either way, which is the part that was easy to
    lose when each adopter maintained its own chain.
    """

    recorder = _Recorder()

    def work() -> None:
        raise RunDeadlineExceeded("past the ceiling")

    with pytest.raises(RunDeadlineExceeded):
        _guard(work, recorder, reraise_deadline=True)
    assert len(recorder.calls) == 1, "re-raising must not skip recording"
    assert recorder.calls[0]["failure_kind"] == FAILURE_DEADLINE_EXCEEDED


def test_a_caller_can_ask_for_a_lost_lease_to_propagate() -> None:
    recorder = _Recorder()

    def work() -> None:
        raise RunLeaseLost("someone else owns this")

    with pytest.raises(RunLeaseLost):
        _guard(work, recorder, reraise_lease_lost=True)
    assert recorder.calls == [], (
        "re-raising a lost lease must still write nothing -- propagating is "
        "about the worker log, not about claiming the row"
    )


def test_the_cancellation_handler_receives_the_exception() -> None:
    """The branch worker records the operator's reason on the row, so it needs
    the exception itself, not just the fact that one happened."""

    recorder = _Recorder()
    seen: list[str] = []
    _guard(
        lambda: (_ for _ in ()).throw(_Cancelled("operator stopped it")),
        recorder,
        cancelled_exception=_Cancelled,
        on_cancelled=lambda exc: seen.append(str(exc)),
    )
    assert seen == ["operator stopped it"]


def test_keyboard_interrupt_is_not_ours_to_record() -> None:
    """A BaseException that is neither Interrupt nor Exception passes through
    untouched -- recording it would be inventing a run failure out of an
    operator hitting Ctrl-C."""

    recorder = _Recorder()

    def work() -> None:
        raise KeyboardInterrupt()

    with pytest.raises(KeyboardInterrupt):
        _guard(work, recorder)
    assert recorder.calls == []
