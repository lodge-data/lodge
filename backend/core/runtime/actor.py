"""The envelope every run actor needs around its work.

``backend.core.runtime`` gives an adopter the lease, the fencing token, the
deadline and the stall detector. What it did not give them was the *shape* of
the actor that uses those things -- so all three adopters wrote it by hand, and
wrote the same thing: parse the ids, claim, hold the lease, and then the same
five-arm ``except`` chain.

Five arms, and every one of them exists because of a specific failure:

- **domain cancellation** -- the operator asked to stop, which is not a
  failure and must not be recorded as one.
- **lease lost** -- somebody else owns this run now. Terminalizing it here is
  exactly the zombie write the fence exists to stop, so this arm records
  *nothing*. It is the one arm whose correct behaviour is to do nothing but
  log, which is also why it was the easiest to get wrong.
- **deadline exceeded** -- the run outlived its ceiling.
- **``Interrupt``** -- dramatiq's ``TimeLimitExceeded`` and ``Shutdown`` are
  ``BaseException`` subclasses, so a bare ``except Exception`` misses them and
  the row is abandoned in ``running`` with ``error`` NULL: stuck forever, no
  explanation. Recorded, then re-raised so dramatiq's own handling is
  unchanged.
- **everything else** -- recorded on the row, then re-raised.

Copying that five times is how the copies drift, and a drifted copy here does
not fail loudly -- it leaves a run wedged in ``running`` with no error, which
is indistinguishable from a lost queue message. One implementation, three
callers.

What stays with the caller is what is genuinely per-subsystem: how to claim,
what work to do, and how to terminalize. Those are passed in.
"""

from __future__ import annotations

import logging
import uuid
from typing import Callable, Protocol

from backend.core.runtime.contract import (
    FAILURE_DEADLINE_EXCEEDED,
    FAILURE_INTERRUPTED,
)
from backend.core.runtime.heartbeat import RunDeadlineExceeded
from backend.core.runtime.lease import RunLeaseLost

logger = logging.getLogger(__name__)


class FailureRecorder(Protocol):
    """Write a terminal failure onto the run row, fenced by the lease token.

    Takes its own session: the work session is usually unusable by the time
    this is called, because the exception that brought us here may well have
    poisoned the transaction.
    """

    def __call__(
        self,
        *,
        run_id: uuid.UUID,
        lease_token: uuid.UUID,
        message: str,
        failure_kind: str | None = None,
    ) -> None: ...


def guard_run(
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    label: str,
    work: Callable[[], None],
    record_failure: FailureRecorder,
    record_interruption: FailureRecorder | None = None,
    cancelled_exception: type[Exception] | None = None,
    on_cancelled: Callable[[BaseException], None] | None = None,
    failure_message: Callable[[Exception], str] = str,
    reraise_deadline: bool = False,
    reraise_lease_lost: bool = False,
) -> None:
    """Run ``work``, terminalizing the run row however it ends.

    ``label`` names the run in logs the way an operator would say it ("tabular
    mapping purge run"), because these lines are read during an incident.

    ``cancelled_exception`` and ``on_cancelled`` come as a pair: a subsystem
    with a cooperative cancellation path passes both, one without passes
    neither. Passing exactly one is a programming error and raises rather than
    silently treating an operator's cancellation as a crash. ``on_cancelled``
    receives the exception, because some subsystems record the operator's
    reason and others only need to know it happened.

    ``failure_message`` lets a subsystem add validated structured context to
    its durable error without changing the shared recorder or exception type.
    It is never called for cancellation, interruption, or lease loss.

    ``reraise_deadline`` and ``reraise_lease_lost`` exist because the adopters
    genuinely disagree, and the disagreement is defensible either way: swallow,
    and dramatiq counts the message as handled (right -- an expired deadline is
    an outcome, not a processing error); re-raise, and the worker log carries a
    traceback at the point of death (also right -- a merge dying mid-flight is
    worth a stack). Rather than pick for everyone, the choice is declared at
    the call site. It defaults to swallowing, which is what two of the three
    do, and what makes a deadline a run-level fact rather than a queue-level
    one.
    """

    if (cancelled_exception is None) != (on_cancelled is None):
        raise ValueError(
            "cancelled_exception and on_cancelled must be passed together: "
            "a cancellation that is caught but not recorded leaves the run "
            "wedged, and one recorded but not caught never fires"
        )

    try:
        work()
    except RunLeaseLost:
        # Deliberately records nothing. Another worker owns this run, and
        # writing to it here is the zombie write the fencing token exists to
        # prevent. Our own writes would be rejected by the fence anyway; the
        # point is not to try.
        logger.warning("%s %s lost its lease; another worker owns it", label, run_id)
        if reraise_lease_lost:
            raise
    except RunDeadlineExceeded as exc:
        record_failure(
            run_id=run_id,
            lease_token=lease_token,
            message=failure_message(exc),
            failure_kind=FAILURE_DEADLINE_EXCEEDED,
        )
        if reraise_deadline:
            raise
    except BaseException as exc:
        # One handler for the remaining arms so their ordering cannot drift
        # apart between adopters. Ordering matters: cancellation is checked
        # before the generic paths because it is not a failure, and Interrupt
        # is matched off BaseException because that is where dramatiq puts it.
        if cancelled_exception is not None and isinstance(exc, cancelled_exception):
            assert on_cancelled is not None  # paired above
            on_cancelled(exc)
            return
        if _is_dramatiq_interrupt(exc):
            logger.warning("%s %s interrupted: %s", label, run_id, type(exc).__name__)
            recorder = record_interruption or record_failure
            try:
                recorder(
                    run_id=run_id,
                    lease_token=lease_token,
                    message=f"worker interrupted: {type(exc).__name__}",
                    failure_kind=FAILURE_INTERRUPTED,
                )
            except Exception:  # noqa: BLE001 - preserve the worker shutdown signal
                logger.exception("%s %s interruption recorder failed", label, run_id)
            raise
        if isinstance(exc, Exception):
            logger.exception("%s %s failed", label, run_id)
            record_failure(
                run_id=run_id,
                lease_token=lease_token,
                message=failure_message(exc),
            )
            raise
        # A BaseException that is neither Interrupt nor Exception -- a
        # KeyboardInterrupt, a SystemExit. Not ours to record or interpret.
        raise


def _is_dramatiq_interrupt(exc: BaseException) -> bool:
    """True for dramatiq's Interrupt, imported lazily.

    Lazily because ``backend.core.runtime`` is imported by API processes that
    have no reason to pull in dramatiq, and an actor envelope is not worth
    making them pay for it.
    """

    try:
        from dramatiq.middleware import Interrupt
    except ImportError:  # pragma: no cover - dramatiq is present in workers
        return False
    return isinstance(exc, Interrupt)


__all__ = ["FailureRecorder", "guard_run"]
