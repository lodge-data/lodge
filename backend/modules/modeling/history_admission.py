"""Explicitly list available model history without certifying retained legacy values."""

import time
from collections.abc import Callable, Sequence
from typing import Generic, NamedTuple, TypeVar

from fastapi import HTTPException, Response
from sqlmodel import Session

T = TypeVar("T")
MISSING_HISTORY_HEADER = "X-Lodge-Missing-History-Count"
PENDING_HISTORY_HEADER = "X-Lodge-Pending-History-Count"
RESTRICTED_HISTORY_HEADER = "X-Lodge-Restricted-History-Count"
#: Verification time one history listing may spend before it reports the rest
#: as pending. A cold entry rescans its inputs (seconds each); stored evidence
#: makes the next request reach further, so repeated requests converge well
#: inside the proxy's 60 second limit.
HISTORY_VERIFICATION_BUDGET_SECONDS = 20.0
# Saved history whose original input evidence cannot be verified now: legacy
# entries without access or schema evidence, and, for a table whose rows can be
# restricted, entries trained on a historical snapshot that carries no row
# authentication or whose original input rows were later edited or removed.
# Each one stays withheld.
UNVERIFIABLE_HISTORY_CODES = frozenset(
    {
        "model_access_evidence_missing",
        "model_schema_evidence_missing",
        "model_input_evidence_missing",
        "model_input_identity_unavailable",
    }
)

# The one refusal about this reader and one entry's own original inputs. Every
# other refusal, such as of the reader or of changed evidence, fails the request.
RESTRICTED_HISTORY_CODES = frozenset({"model_inputs_restricted"})


class HistoryPartition(NamedTuple, Generic[T]):
    """Saved history split by whether this reader may see each entry now."""

    kept: list[T]
    withheld: list[T]
    restricted: list[T]
    pending: list[T]


def _refused_with(exc: HTTPException, status: int, codes: frozenset[str]) -> bool:
    return (
        exc.status_code == status
        and isinstance(exc.detail, dict)
        and exc.detail.get("code") in codes
    )


def is_unverifiable_history(exc: HTTPException) -> bool:
    return _refused_with(exc, 409, UNVERIFIABLE_HISTORY_CODES)


def is_restricted_history(exc: HTTPException) -> bool:
    return _refused_with(exc, 403, RESTRICTED_HISTORY_CODES)


def available_history(
    session: Session,
    rows: Sequence[T],
    require: Callable[[Session, T], object],
    response: Response,
    *,
    available_only: bool,
) -> list[T]:
    """Only an explicit available-only request may omit saved history.

    It omits entries whose evidence cannot be verified and entries this reader
    may not open. Invalid evidence and refusals of the reader still fail the
    whole request. The response counts every omitted entry without naming it.
    Entries not verified within the time budget are reported as pending.
    Ordinary history requests retain their explicit refusal.
    """
    if not available_only:
        for row in rows:
            require(session, row)
        return list(rows)
    history = partition_history(
        session,
        rows,
        require,
        omit_restricted=True,
        deadline=time.monotonic() + HISTORY_VERIFICATION_BUDGET_SECONDS,
    )
    response.headers[MISSING_HISTORY_HEADER] = str(len(history.withheld))
    response.headers[RESTRICTED_HISTORY_HEADER] = str(len(history.restricted))
    response.headers[PENDING_HISTORY_HEADER] = str(len(history.pending))
    return history.kept


def partition_history(
    session: Session,
    rows: Sequence[T],
    require: Callable[[Session, T], object],
    *,
    omit_restricted: bool = False,
    deadline: float | None = None,
) -> HistoryPartition[T]:
    """Split saved history; a refusal that may not be omitted propagates.

    ``omit_restricted`` also sets aside entries this reader may not open.
    Entries left once ``deadline`` (a ``time.monotonic`` value) passes are
    pending: neither shown nor withheld, only counted.
    """
    history: HistoryPartition[T] = HistoryPartition([], [], [], [])
    for index, row in enumerate(rows):
        if deadline is not None and time.monotonic() >= deadline:
            history.pending.extend(rows[index:])
            break
        try:
            require(session, row)
        except HTTPException as exc:
            if is_unverifiable_history(exc):
                history.withheld.append(row)
            elif omit_restricted and is_restricted_history(exc):
                history.restricted.append(row)
            else:
                raise
        else:
            history.kept.append(row)
    return history
