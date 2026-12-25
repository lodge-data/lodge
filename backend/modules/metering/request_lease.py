"""Storage operations counted against one reservation per request, not one each.

Every metered storage call used to commit its own admission before the
provider call and its own settlement after it: two transactions and about ten
statements per operation. A cold time-series read of eight instruments made
~200 such calls, so half of its 20 seconds was bookkeeping rather than bytes.

Inside an HTTP request the middleware opens a lease. The first operation
reserves a block of ``BLOCK`` operations in one admission (per scope, as
before), later operations count against it in memory, and the middleware
settles every block for exactly the operations it covered when the response
is done. Totals, per-tenant attribution and any priced overage are unchanged;
only the number of admission rows and transactions falls.

The cap stays exact: when a whole block would not fit under an allowance, the
reservation retries for the single operation, which is admitted or refused on
precisely the terms the per-call path used. Work outside a request (workers,
background threads that outlive their request) keeps the per-call path.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass, field

from backend.core.db.session import get_control_session
from backend.modules.metering.admission import AdmissionRefused, settle_many
from backend.modules.metering.resources import admit_scoped_resources

logger = logging.getLogger(__name__)

BLOCK = 32
# A block is settled once it is full, or once it is this old: a crash can then
# lose at most one partial block, and usage lands within a minute of the
# billing period the per-call path would have booked it to.
BLOCK_MAX_AGE_S = 60.0
LEASED_METRICS = frozenset({"storage_operations"})


@dataclass
class _Block:
    reservations: list[tuple[uuid.UUID, uuid.UUID | None]]
    reserved: int
    used: int = 0
    opened: float = field(default_factory=time.monotonic)
    settled: bool = False


@dataclass
class RequestLease:
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _blocks: dict[tuple[str, uuid.UUID | None, uuid.UUID | None, bool], list[_Block]] = field(
        default_factory=dict
    )
    closed: bool = False

    def take(
        self,
        *,
        metric: str,
        tenant_id: uuid.UUID | None,
        project_id: uuid.UUID | None,
        quantity: int,
        enforce: bool,
    ) -> bool:
        """Count ``quantity`` operations here; False tells the caller to meter per call."""

        if metric not in LEASED_METRICS or quantity != 1:
            return False
        key = (metric, tenant_id, project_id, enforce)
        # One request's threads serialise here; other requests hold their own lease.
        with self._lock:
            if self.closed:
                return False
            blocks = self._blocks.setdefault(key, [])
            current = blocks[-1] if blocks else None
            if (
                current is not None
                and current.used < current.reserved
                and time.monotonic() - current.opened < BLOCK_MAX_AGE_S
            ):
                current.used += 1
                return True
            if current is not None and not current.settled:
                _settle([current])
            block = self._reserve(metric, tenant_id, project_id, enforce)
            if block is None:
                return False
            block.used = 1
            blocks.append(block)
            return True

    def _reserve(
        self, metric: str, tenant_id: uuid.UUID | None, project_id: uuid.UUID | None, enforce: bool
    ) -> _Block | None:
        for size in (BLOCK, 1):
            try:
                with get_control_session() as session:
                    rows = admit_scoped_resources(
                        session,
                        tenant_id=tenant_id,
                        project_id=project_id,
                        quantities={metric: size},
                        operation_id=uuid.uuid4(),
                        kind="operation",
                        enforce=enforce,
                    )
                    for row in rows:
                        row.details = {**row.details, "operation": "request_lease"}
                    session.flush()
                    # Read before commit: committed rows expire, and the session closes.
                    reservations = [(row.id, row.tenant_id) for row in rows]
                    session.commit()
            except AdmissionRefused:
                # A block that would cross the allowance must not refuse an
                # operation the per-call path would admit; retry for one.
                if size == 1:
                    raise
                continue
            if not reservations:
                # Nothing is metered for this scope; remember that instead of
                # asking the policy again for every later operation.
                return _Block([], reserved=2**62)
            return _Block(reservations, reserved=size)
        return None

    def pending(self) -> bool:
        with self._lock:
            return any(not b.settled for blocks in self._blocks.values() for b in blocks)

    def close(self) -> list[_Block]:
        """Stop leasing and return the blocks that still need settling."""

        with self._lock:
            self.closed = True
            return [b for blocks in self._blocks.values() for b in blocks if not b.settled]


def _items(blocks: list[_Block]) -> list[tuple[uuid.UUID, uuid.UUID | None, int | None]]:
    return [
        (admission_id, tenant_id, block.used)
        for block in blocks
        for admission_id, tenant_id in block.reservations
    ]


def _settle(blocks: list[_Block], session=None) -> None:
    """Settle ``blocks`` for exactly the operations they covered."""

    items = _items(blocks)
    if items:
        if session is not None:
            settle_many(session, items)
        else:
            with get_control_session() as own:
                settle_many(own, items)
                own.commit()
    for block in blocks:
        block.settled = True


_current: ContextVar[RequestLease | None] = ContextVar("metering_request_lease", default=None)


def current_lease() -> RequestLease | None:
    return _current.get()


def open_lease():
    """Start a lease for the current context; returns the token ``detach_lease`` needs."""

    return _current.set(RequestLease())


def detach_lease(token) -> RequestLease | None:
    """Stop the context's lease. Call from the context that opened it."""

    lease = _current.get()
    _current.reset(token)
    return lease


def settle_lease(lease: RequestLease | None, session=None) -> None:
    """Settle what the lease still holds; inside ``session`` when one is given.

    On failure the exact counts are logged, so the reservations can be
    reconciled by hand rather than left pending with the usage unknown.
    """

    if lease is None:
        return
    blocks = lease.close()
    try:
        _settle(blocks, session)
    except Exception:
        logger.exception("Storage lease settlement failed; usage=%s", _items(blocks))
        raise


__all__ = ["BLOCK", "RequestLease", "current_lease", "detach_lease", "open_lease", "settle_lease"]
