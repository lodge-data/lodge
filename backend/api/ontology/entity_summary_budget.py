"""Bound database work performed by a time-series summary."""

from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlmodel import Session


def _is_statement_timeout(exc: OperationalError) -> bool:
    """A cancellation this budget asked for, not an unrelated database fault.

    Matched on SQLSTATE 57014 rather than on message text, so a localized or
    reworded server keeps the distinction. Anything else -- a dropped
    connection, a deadlock -- must keep propagating as the error it is.
    """

    return getattr(getattr(exc, "orig", None), "pgcode", None) == "57014"


@contextmanager
def _summary_budget(session: Session) -> Iterator[None]:
    """Stop a summary read once its answer can no longer be delivered."""

    session.execute(text(f"SET LOCAL statement_timeout = '{_SUMMARY_STATEMENT_BUDGET_MS}ms'"))
    try:
        yield
    except OperationalError as exc:
        if not _is_statement_timeout(exc):
            raise
        # 503 and not 504: the request is refused rather than timed out
        # upstream, and it is the same answer ``_summary_slot`` already gives
        # for the same underlying reason -- summary capacity is exhausted.
        raise HTTPException(
            status_code=503,
            detail=(
                "This time-series summary took longer than the request budget. "
                "Narrow the cohort, the property list, or the time range."
            ),
            headers={"Retry-After": "5"},
        ) from exc


# The gateway abandons an ``/api/`` request after 60s
# (``nginx/nginx.conf``, ``proxy_read_timeout``). A summary read that passes
# that mark can no longer reach the caller, but nothing told the database
# that: it ran on, holding one of ``_SUMMARY_SLOTS``' two permits and one
# connection out of a pool of ten, for a result already discarded.
#
# That is not a rounding error. Production cohort summaries average 93 to 113
# seconds against a 36-million-row cache, so for a third to a half of every
# such read the work was already undeliverable, and the two scarce things it
# held were exactly the ones other callers queue for -- which is how one slow
# cohort turns into unrelated endpoints timing out behind it.
#
# Bounded just under the gateway so the work stops when its result stops being
# deliverable. This does not make the read faster; it stops a read that has
# already lost from taking anything else down with it, and turns a silent
# gateway timeout into an answer the caller can act on.
_SUMMARY_STATEMENT_BUDGET_MS = 55_000


def _no_gate() -> None:
    return None


def _lazy_summary_slot(stack: ExitStack, slot: Callable[[], Any]) -> Callable[[], None]:
    """A gate that takes one summary slot, once, when expensive work begins."""

    taken = False

    def gate() -> None:
        nonlocal taken
        if not taken:
            stack.enter_context(slot())
            taken = True

    return gate
