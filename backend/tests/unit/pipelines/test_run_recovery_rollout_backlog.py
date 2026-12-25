"""Recovery offer reservations absorb broker backlog after a rollout pause."""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.core.runtime.lease import Claimed, Refused, claim_run
from backend.core.runtime.recovery import sweep_run_kind
from backend.tests.unit.misc.run_lifecycle_helpers import ago, backdate, make_probe_run, probe_run_kind

pytestmark = pytest.mark.integration


def test_dispatch_ttl_bounds_paused_offers_and_old_messages_claim_exactly_once(
    db_session: Session,
    dispatches,
) -> None:
    kind = probe_run_kind()
    run = make_probe_run(db_session, created_at=ago(minutes=30))

    assert sweep_run_kind(db_session, kind).dispatched == 1
    for _ in range(4):
        assert sweep_run_kind(db_session, kind).dispatched == 0
    assert len(dispatches) == 1

    # A long rollout pause can outlive the offer TTL. One additional broker
    # message is then allowed; the reservation still prevents a hot enqueue on
    # every scheduler tick.
    backdate(db_session, run, dispatch_expires_at=ago(seconds=1))
    assert sweep_run_kind(db_session, kind).dispatched == 1
    for _ in range(4):
        assert sweep_run_kind(db_session, kind).dispatched == 0
    assert len(dispatches) == 2

    # Both messages are tokenless. Whichever reaches the actor first takes the
    # fenced lease; all accumulated messages refuse without mutating ownership.
    winner = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(winner, Claimed)
    for _ in range(5):
        assert isinstance(claim_run(db_session, kind, run.id), Refused)

    db_session.refresh(run)
    assert run.lease_token == winner.lease_token
    assert run.attempt_count == 1
    assert run.dispatch_count == 2
