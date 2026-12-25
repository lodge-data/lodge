"""Durable run failures retain complete diagnostic evidence behind the lease fence."""

import uuid

import pytest
from sqlalchemy import Text
from sqlmodel import Session

from backend.core.ops.tasks.system.run_recovery import ADOPTED_RUN_KINDS
from backend.core.runtime.lease import Claimed, RunLeaseLost, claim_run, fail_run
from backend.tests.unit.misc.run_lifecycle_helpers import make_probe_run, probe_run_kind

pytestmark = pytest.mark.integration


def test_registered_run_error_columns_store_unbounded_evidence() -> None:
    for kind in ADOPTED_RUN_KINDS:
        if kind.error_field is None:
            continue
        column = kind.model.__table__.c[kind.error_field]
        assert isinstance(column.type, Text), kind.name
        assert column.type.length is None, kind.name


def test_fenced_failure_persists_complete_error_and_rejects_stale_owner(
    db_session: Session,
) -> None:
    kind = probe_run_kind()
    run = make_probe_run(db_session)
    claim = claim_run(db_session, kind, run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    error = "Synthetic diagnostic\n" + "record-αβγ\n" * 1500 + "FINAL_DIAGNOSTIC_TAIL"
    fail_run(db_session, kind, run.id, lease_token=claim.lease_token, error=error)
    db_session.commit()
    db_session.refresh(run)
    assert run.error == error
    assert run.error.endswith("FINAL_DIAGNOSTIC_TAIL")
    assert run.lease_token is None
    with pytest.raises(RunLeaseLost):
        fail_run(db_session, kind, run.id, lease_token=uuid.uuid4(), error="stale overwrite")
    db_session.rollback()
    db_session.refresh(run)
    assert run.error == error
