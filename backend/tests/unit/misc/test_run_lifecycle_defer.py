"""External scan polls release their lease without extending their deadline."""

import uuid

import pytest

from backend.core.runtime.defer import defer_run
from backend.core.runtime.lease import (
    REFUSED_DEADLINE,
    Claimed,
    Refused,
    RunLeaseLost,
    claim_run,
)
from backend.tests.unit.misc.run_lifecycle_helpers import (
    ago,
    backdate,
    make_probe_run,
    probe_run_kind,
)


def test_successful_polls_preserve_the_deadline_and_do_not_exhaust_attempts(db_session):
    kind = probe_run_kind()
    run = make_probe_run(db_session)
    deadline = None
    for _ in range(kind.max_attempts + 2):
        claim = claim_run(db_session, kind, run.id)
        assert isinstance(claim, Claimed)
        db_session.commit()
        db_session.refresh(run)
        deadline = deadline or run.deadline_at
        defer_run(db_session, kind, run.id, lease_token=claim.lease_token)
        db_session.commit()
        db_session.refresh(run)
        assert run.deadline_at == deadline
        assert run.status == "queued" and run.attempt_count == 0
        assert run.lease_token is None and run.lease_expires_at is None
    backdate(db_session, run, deadline_at=ago(seconds=1))
    refusal = claim_run(db_session, kind, run.id)
    assert isinstance(refusal, Refused) and refusal.reason == REFUSED_DEADLINE


def test_a_stale_worker_cannot_release_the_current_lease(db_session):
    kind = probe_run_kind()
    run = make_probe_run(db_session)
    claim = claim_run(db_session, kind, run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    with pytest.raises(RunLeaseLost):
        defer_run(db_session, kind, run.id, lease_token=uuid.uuid4())
    db_session.rollback()
    db_session.refresh(run)
    assert run.status == "running" and run.lease_token == claim.lease_token
