"""Pin the audit-chain watermark contract.

Three behaviors anchored:

1. Every authorized chain insert advances the singleton watermark in
   the same transaction (record_event is the chain-aware path).
2. ``verify_chain`` returns ``status="verified"`` only when the
   watermark matches the walked head AND row count.
3. Tail truncation — deleting the most recent N rows — is detected
   as ``status="truncated"`` even though the surviving chain is
   internally consistent (which is the entire point of the
   watermark; the in-chain prev_hash check alone passes).
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, select

from backend.core.ops.audit_chain import verify_chain
from backend.core.ops.audit_log import record_event
from backend.models.audit.chain_watermarks import (
    WATERMARK_ROW_ID,
    AuditChainWatermark,
)
from backend.models.audit.logs import AuditLog
from backend.tests.support.audit_chain_tampering import audit_chain_tampering

pytestmark = pytest.mark.integration


def _ensure_watermark_singleton(db_session: Session) -> AuditChainWatermark:
    """Test fixture's create_all skips the migration's INSERT, so
    bootstrap the singleton row once per test that needs it.

    Mirrors what migration 0100 does: count the existing audit log
    and stamp the watermark to match. Subsequent ``record_event``
    calls advance from there, so tests that seed audit rows BEFORE
    the watermark exists still anchor cleanly."""
    existing = db_session.get(AuditChainWatermark, WATERMARK_ROW_ID)
    if existing is not None:
        return existing
    from datetime import datetime, timezone

    rows = list(
        db_session.scalars(select(AuditLog).order_by(AuditLog.created_at.asc(), AuditLog.id.asc()))
    )
    latest_hash = rows[-1].row_hash if rows else None
    wm = AuditChainWatermark(
        id=WATERMARK_ROW_ID,
        total_rows=len(rows),
        latest_hash=latest_hash,
        updated_at=datetime.now(timezone.utc),
    )
    db_session.add(wm)
    db_session.commit()
    db_session.refresh(wm)
    return wm


class TestRecordEventAdvancesWatermark:
    def test_first_record_creates_consistent_watermark(
        self, db_session: Session, async_redis
    ) -> None:
        """``async_redis`` is requested so the test's tx doesn't
        leak into a real Redis cache for the audit-streaming
        enqueue path; the call is fire-and-forget but importing
        ``enqueue_delivery`` would otherwise touch a live client.
        """
        del async_redis
        # Clear any pre-existing rows from other tests' audit
        # writes so the count math is clean. The watermark is
        # backfilled to (count, last_hash) AFTER the wipe.
        with audit_chain_tampering(db_session):
            db_session.query(AuditLog).delete()
        db_session.query(AuditChainWatermark).delete()
        db_session.commit()
        _ensure_watermark_singleton(db_session)

        record_event(
            session=db_session,
            event_type="test.first",
            details={"k": "v"},
        )
        db_session.expire_all()
        wm = db_session.get(AuditChainWatermark, WATERMARK_ROW_ID)
        rows = list(db_session.scalars(select(AuditLog)))
        assert wm is not None
        assert wm.total_rows == 1
        assert wm.latest_hash == rows[-1].row_hash

    def test_n_records_advance_watermark_n_times(self, db_session: Session, async_redis) -> None:
        del async_redis
        with audit_chain_tampering(db_session):
            db_session.query(AuditLog).delete()
        db_session.query(AuditChainWatermark).delete()
        db_session.commit()
        _ensure_watermark_singleton(db_session)

        for i in range(5):
            record_event(
                session=db_session,
                event_type="test.bulk",
                details={"i": i},
            )
        db_session.expire_all()
        wm = db_session.get(AuditChainWatermark, WATERMARK_ROW_ID)
        rows = list(db_session.scalars(select(AuditLog).order_by(AuditLog.created_at.asc())))
        assert wm is not None
        assert wm.total_rows == 5
        assert wm.latest_hash == rows[-1].row_hash


class TestVerifyChainTailTruncationDetection:
    def test_clean_chain_with_watermark_returns_verified(
        self, db_session: Session, async_redis
    ) -> None:
        del async_redis
        with audit_chain_tampering(db_session):
            db_session.query(AuditLog).delete()
        db_session.query(AuditChainWatermark).delete()
        db_session.commit()
        _ensure_watermark_singleton(db_session)

        for i in range(3):
            record_event(
                session=db_session,
                event_type="test.verify",
                details={"i": i},
            )
        result = verify_chain(db_session)
        assert result.ok
        assert result.status == "verified"
        assert result.total_rows == 3

    def test_tail_truncation_detected(self, db_session: Session, async_redis) -> None:
        """Pin: delete the last row from a 5-row chain. The
        remaining 4 rows are internally consistent (each row's
        prev_hash is its predecessor's row_hash, unchanged). The
        in-chain verifier alone returns ok. The watermark catches
        it.
        """
        del async_redis
        with audit_chain_tampering(db_session):
            db_session.query(AuditLog).delete()
        db_session.query(AuditChainWatermark).delete()
        db_session.commit()
        _ensure_watermark_singleton(db_session)

        for i in range(5):
            record_event(
                session=db_session,
                event_type="test.tail",
                details={"i": i},
            )
        db_session.expire_all()

        # Sanity: chain reports 5 verified pre-tamper.
        before = verify_chain(db_session)
        assert before.ok
        assert before.total_rows == 5

        # Tamper: delete the most recent row directly.
        last = list(
            db_session.scalars(
                select(AuditLog).order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(1)
            )
        )[0]
        with audit_chain_tampering(db_session):
            db_session.delete(last)
            db_session.commit()
        db_session.expire_all()

        result = verify_chain(db_session)
        assert not result.ok
        assert result.status == "truncated"
        assert result.verified_rows == 4
        # Reason mentions both walked count and watermark count so
        # an operator can correlate the gap.
        assert "watermark" in (result.first_tamper_reason or "")

    def test_tail_truncation_to_empty(self, db_session: Session, async_redis) -> None:
        """Edge: truncate ALL rows. Chain walks zero rows; watermark
        says there should be N. Without the early-return guard, the
        ``prev_hash != watermark.latest_hash`` check would fire on
        an empty chain — but the verifier should still report
        ``truncated`` because total_rows < watermark.total_rows.
        """
        del async_redis
        with audit_chain_tampering(db_session):
            db_session.query(AuditLog).delete()
        db_session.query(AuditChainWatermark).delete()
        db_session.commit()
        _ensure_watermark_singleton(db_session)

        for i in range(3):
            record_event(
                session=db_session,
                event_type="test.empty",
                details={"i": i},
            )
        with audit_chain_tampering(db_session):
            db_session.query(AuditLog).delete()
        db_session.commit()
        db_session.expire_all()

        result = verify_chain(db_session)
        assert not result.ok
        assert result.status == "truncated"

    def test_tampered_watermark_signature_detected(self, db_session: Session, async_redis) -> None:
        """Pin the HMAC defense: an attacker who deletes tail rows
        AND rewrites the watermark row to match (count + latest_hash
        consistent with the new shorter chain) cannot forge the
        signature without ``LODGE_SECRET_KEY``. The verifier
        recomputes the HMAC and reports ``tampered`` on mismatch."""
        del async_redis
        with audit_chain_tampering(db_session):
            db_session.query(AuditLog).delete()
        db_session.query(AuditChainWatermark).delete()
        db_session.commit()
        _ensure_watermark_singleton(db_session)

        for i in range(4):
            record_event(
                session=db_session,
                event_type="test.sig",
                details={"i": i},
            )
        db_session.expire_all()

        # Simulate an attacker with SQL access who rewrites the
        # watermark fields directly. Don't recompute the signature —
        # they don't have the secret. The (count, hash) tuple looks
        # internally consistent with what the chain would say after
        # deleting rows, but the HMAC won't match.
        wm = db_session.get(AuditChainWatermark, WATERMARK_ROW_ID)
        assert wm is not None
        wm.total_rows = 1
        wm.latest_hash = "deadbeef" * 8
        # Leave wm.signature unchanged → it now disagrees with the
        # new (count, hash) tuple.
        db_session.add(wm)
        db_session.commit()
        db_session.expire_all()

        result = verify_chain(db_session)
        assert not result.ok
        assert result.status == "tampered"
        assert "signature mismatch" in (result.first_tamper_reason or "")

    def test_missing_watermark_falls_back_to_legacy_behavior(
        self, db_session: Session, async_redis
    ) -> None:
        """Pin: a deployment that never ran migration 0100 has no
        watermark row. ``verify_chain`` must still work as before
        (just without tail-truncation detection) so legacy fixtures
        and the SOC2 endpoint don't break."""
        del async_redis
        with audit_chain_tampering(db_session):
            db_session.query(AuditLog).delete()
        db_session.query(AuditChainWatermark).delete()
        db_session.commit()
        _ensure_watermark_singleton(db_session)

        for i in range(2):
            record_event(
                session=db_session,
                event_type="test.legacy",
                details={"i": i},
            )

        # Now simulate "watermark missing": delete it.
        db_session.query(AuditChainWatermark).delete()
        db_session.commit()
        db_session.expire_all()

        result = verify_chain(db_session)
        # In-chain checks still pass; we just lose the
        # truncation-detection check.
        assert result.ok
        assert result.status == "verified"


class TestVerifyChainConcurrentAppend:
    def test_append_during_walk_is_not_reported_truncated(
        self, db_session: Session, async_redis, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Regression for the false ``truncated`` the hourly verifier raised on
        prod (~15% of runs, Dec 2026): an authorized append committed while the
        walk was running, the watermark was read after the walk, and it ran one
        row ahead of the walked chain.

        The append here lands mid-walk: the walk's statement snapshot already
        excludes it, but the watermark (row and session object) includes it.
        The verifier must compare the walk against the watermark it read before
        walking, and the next run must verify the appended row.
        """
        del async_redis
        import backend.core.ops.audit_chain as audit_chain

        with audit_chain_tampering(db_session):
            db_session.query(AuditLog).delete()
        db_session.query(AuditChainWatermark).delete()
        db_session.commit()
        _ensure_watermark_singleton(db_session)
        for i in range(3):
            record_event(session=db_session, event_type="test.race", details={"i": i})
        db_session.expire_all()

        original_compute = audit_chain.compute_row_hash
        appended: list[str | None] = []

        def compute_and_append_once(prev_hash, row):  # type: ignore[no-untyped-def]
            if not appended:
                appended.append(None)
                appended[0] = record_event(
                    session=db_session,
                    event_type="test.race.concurrent",
                    details={},
                    required=True,
                    defer_commit=True,
                )
            return original_compute(prev_hash, row)

        monkeypatch.setattr(audit_chain, "compute_row_hash", compute_and_append_once)
        during = verify_chain(db_session)
        monkeypatch.setattr(audit_chain, "compute_row_hash", original_compute)

        assert appended and appended[0] is not None
        assert during.status == "verified", during.first_tamper_reason
        assert during.verified_rows == 3

        db_session.commit()
        db_session.expire_all()
        after = verify_chain(db_session)
        assert after.status == "verified", after.first_tamper_reason
        assert after.verified_rows == 4

    def test_tail_truncation_still_detected_with_bounded_walk(
        self, db_session: Session, async_redis
    ) -> None:
        """Bounding the walk by the watermark count must not hide a deleted
        row in the middle-to-tail range: the walk ends short and the head
        differs from the watermark."""
        del async_redis
        with audit_chain_tampering(db_session):
            db_session.query(AuditLog).delete()
        db_session.query(AuditChainWatermark).delete()
        db_session.commit()
        _ensure_watermark_singleton(db_session)
        for i in range(4):
            record_event(session=db_session, event_type="test.bound", details={"i": i})
        db_session.expire_all()

        last_two = list(
            db_session.scalars(
                select(AuditLog).order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(2)
            )
        )
        with audit_chain_tampering(db_session):
            for row in last_two:
                db_session.delete(row)
            db_session.commit()
        db_session.expire_all()

        result = verify_chain(db_session)
        assert result.status == "truncated"
        assert result.verified_rows == 2
        assert "watermark expects 4 rows" in (result.first_tamper_reason or "")

    def test_unsigned_watermark_does_not_bound_the_walk(
        self, db_session: Session, async_redis
    ) -> None:
        """An attacker who nulls the signature and shrinks ``total_rows`` must
        not hide the tail: an untrusted watermark leaves the walk unbounded and
        the count mismatch is reported."""
        del async_redis
        with audit_chain_tampering(db_session):
            db_session.query(AuditLog).delete()
        db_session.query(AuditChainWatermark).delete()
        db_session.commit()
        _ensure_watermark_singleton(db_session)
        for i in range(3):
            record_event(session=db_session, event_type="test.unsigned", details={"i": i})
        db_session.expire_all()

        first = list(
            db_session.scalars(
                select(AuditLog).order_by(AuditLog.created_at.asc(), AuditLog.id.asc()).limit(1)
            )
        )[0]
        wm = db_session.get(AuditChainWatermark, WATERMARK_ROW_ID)
        assert wm is not None
        wm.total_rows = 1
        wm.latest_hash = first.row_hash
        wm.signature = None
        db_session.add(wm)
        db_session.commit()
        db_session.expire_all()

        result = verify_chain(db_session)
        assert result.status == "truncated"
        assert result.verified_rows == 3
