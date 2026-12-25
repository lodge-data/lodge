"""Expired housekeeping never waits for the transaction requesting an assertion."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.db_assertions import sign_auth_assertion

pytestmark = pytest.mark.integration
_AUDIENCE = "lodge-db:receipt-contention"
_VERIFY = text("SELECT lodge_private.verify_auth_assertion(:payload,:signature,:audience)")


def _parameters():
    payload, signature = sign_auth_assertion(_AUDIENCE, {"purpose": "receipt contention"})
    return {"payload": payload, "signature": signature, "audience": _AUDIENCE}


def test_expired_locked_receipt_does_not_block_independent_verification(owner_engine):
    expired = uuid.uuid4()
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO lodge_private.auth_claim_receipts(nonce,expires_at) "
                "VALUES(:id,now()-interval '1 minute')"
            ),
            {"id": expired},
        )
    with Session(owner_engine) as publisher, Session(owner_engine) as allocation:
        # This is the actual copy interleaving: the first verifier's expired
        # row deletion remains uncommitted while it asks a second connection
        # to verify fresh output-allocation evidence.
        publisher.execute(
            text("DELETE FROM lodge_private.auth_claim_receipts WHERE nonce=:id"),
            {"id": expired},
        )
        allocation.execute(text("SET LOCAL lock_timeout='1s'"))
        parameters = _parameters()
        assert allocation.scalar(_VERIFY, parameters)["purpose"] == "receipt contention"
        allocation.commit()
        with pytest.raises(DBAPIError) as error, allocation.begin_nested():
            allocation.scalar(_VERIFY, parameters)
        assert error.value.orig.pgcode == "42501"
        publisher.rollback()
    with owner_engine.begin() as connection:
        assert (
            connection.scalar(
                text("SELECT count(*) FROM lodge_private.auth_claim_receipts WHERE nonce=:id"),
                {"id": expired},
            )
            == 1
        )
        connection.execute(
            text("DELETE FROM lodge_private.auth_claim_receipts WHERE nonce=:id"),
            {"id": expired},
        )


def test_current_nonce_is_never_skipped_during_concurrent_replay(owner_engine):
    with Session(owner_engine) as original, Session(owner_engine) as replay:
        parameters = _parameters()
        assert original.scalar(_VERIFY, parameters)["purpose"] == "receipt contention"
        replay.execute(text("SET LOCAL lock_timeout='200ms'"))
        with pytest.raises(DBAPIError) as error:
            replay.scalar(_VERIFY, parameters)
        assert error.value.orig.pgcode == "55P03"
        replay.rollback()
        original.commit()
        with pytest.raises(DBAPIError) as error:
            replay.scalar(_VERIFY, parameters)
        assert error.value.orig.pgcode == "42501"
        replay.rollback()
