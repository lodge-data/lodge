"""Unit tests for the audit_log hash chain.

Covers canonicalization stability, chain construction on live
inserts through ``record_event``, and tamper detection via
``verify_chain``.
"""

from __future__ import annotations

import inspect
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, select

from backend.api.admin.audit import verify_audit_chain
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ops.audit_chain import (
    canonicalize_row,
    compute_row_hash,
    normalize_row_timestamps_for_hash,
    reset_chain_watermark,
    validate_chain_watermark,
    verify_chain,
)
from backend.core.ops.audit_log import record_event
from backend.models.audit.chain_watermarks import WATERMARK_ROW_ID, AuditChainWatermark
from backend.models.audit.logs import AuditLog
from backend.tests.support.audit_chain_tampering import audit_chain_tampering

pytestmark = pytest.mark.unit


def test_verify_route_runs_sync_chain_walk_in_fastapi_threadpool() -> None:
    endpoint = inspect.unwrap(verify_audit_chain)

    assert not inspect.iscoroutinefunction(endpoint), (
        "audit verification uses a synchronous SQLModel session and must remain "
        "a sync function so FastAPI runs the full chain walk in the request threadpool"
    )


def _emit(session: Session, verb: str) -> None:
    """Use actor_email (no FK) rather than ``actor=`` so each
    test row can land without needing a seeded user row for
    every synthesized admin UUID."""
    record_event(
        session=session,
        event_type=verb,
        actor_email="audit-chain-test@local",
    )


class TestCanonicalization:
    def test_deterministic(self) -> None:
        """Same row bytes twice → identical canonical form.
        Defends against a future Python or SQLAlchemy upgrade
        shifting dict-ordering under the hasher."""
        row = AuditLog(
            id=uuid.UUID("11111111-2222-3333-4444-555555555555"),
            event_type="t",
            outcome="success",
            details={"z": 1, "a": 2},
        )
        a = canonicalize_row(row)
        b = canonicalize_row(row)
        assert a == b

    def test_details_key_order_stable(self) -> None:
        """Dict insertion order must not affect the hash."""
        row_a = AuditLog(
            id=uuid.uuid4(),
            event_type="t",
            outcome="success",
            details={"a": 1, "b": 2, "c": 3},
        )
        row_b = AuditLog(
            id=row_a.id,
            created_at=row_a.created_at,
            event_type="t",
            outcome="success",
            details={"c": 3, "b": 2, "a": 1},
        )
        assert canonicalize_row(row_a) == canonicalize_row(row_b)

    def test_timestamp_normalization_preserves_utc_instant(self) -> None:
        """TIMESTAMPTZ inserts must keep the same instant that we hash.

        Stripping tzinfo makes Postgres reinterpret the value in the session
        timezone, so verification sees a shifted timestamp and the chain breaks.
        """
        row = AuditLog(
            id=uuid.uuid4(),
            created_at=datetime(2026, 6, 6, 18, 56, 23, tzinfo=timezone.utc),
            updated_at=datetime(2026, 6, 6, 18, 56, 24, tzinfo=timezone.utc),
            event_type="t",
            outcome="success",
        )
        normalize_row_timestamps_for_hash(row)
        assert row.created_at == datetime(2026, 6, 6, 18, 56, 23, tzinfo=timezone.utc)
        assert row.updated_at == datetime(2026, 6, 6, 18, 56, 24, tzinfo=timezone.utc)


class TestWatermarkValidation:
    @staticmethod
    def _watermark(session: Session) -> AuditChainWatermark:
        watermark = session.get(AuditChainWatermark, WATERMARK_ROW_ID)
        if watermark is None:
            watermark = AuditChainWatermark(
                id=WATERMARK_ROW_ID,
                total_rows=0,
                latest_hash=None,
                signature=None,
                updated_at=datetime.now(timezone.utc),
            )
            session.add(watermark)
            session.commit()
        return watermark

    def test_unsigned_watermark_is_allowed_only_for_legacy_verification(
        self,
        db_session: Session,
    ) -> None:
        watermark = self._watermark(db_session)
        watermark.total_rows = 0
        watermark.latest_hash = None
        watermark.signature = None
        db_session.add(watermark)
        db_session.commit()

        assert (
            validate_chain_watermark(
                db_session,
                total_rows=0,
                latest_hash=None,
            )
            is None
        )
        assert (
            validate_chain_watermark(
                db_session,
                total_rows=0,
                latest_hash=None,
                require_signed=True,
            )
            == "audit_chain_watermark is unsigned"
        )

    def test_signed_watermark_must_match_walked_head(self, db_session: Session) -> None:
        self._watermark(db_session)
        reset_chain_watermark(db_session, total_rows=1, latest_hash="a" * 64)
        db_session.commit()

        issue = validate_chain_watermark(
            db_session,
            total_rows=0,
            latest_hash=None,
            require_signed=True,
        )

        assert issue is not None
        assert "head mismatch" in issue

    def test_valid_signed_watermark_has_no_issue(self, db_session: Session) -> None:
        self._watermark(db_session)
        reset_chain_watermark(db_session, total_rows=0, latest_hash=None)
        db_session.commit()

        assert (
            validate_chain_watermark(
                db_session,
                total_rows=0,
                latest_hash=None,
                require_signed=True,
            )
            is None
        )


class TestRecordEventChainsWrites:
    def test_first_row_prev_hash_is_null(self, db_session: Session) -> None:
        """Fresh DB: first row has prev_hash=None."""
        # Ensure table is empty for this test.
        with audit_chain_tampering(db_session):
            db_session.query(AuditLog).delete()
        db_session.commit()
        _emit(db_session, "t.first")
        rows = list(db_session.scalars(select(AuditLog)).all())
        assert len(rows) == 1
        assert rows[0].prev_hash is None
        assert rows[0].row_hash is not None
        assert len(rows[0].row_hash) == 64  # SHA-256 hex

    def test_subsequent_rows_chain(self, db_session: Session) -> None:
        with audit_chain_tampering(db_session):
            db_session.query(AuditLog).delete()
        db_session.commit()
        for verb in ("t.a", "t.b", "t.c"):
            _emit(db_session, verb)
        rows = list(
            db_session.scalars(
                select(AuditLog).order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
            ).all()
        )
        assert len(rows) == 3
        # Row N's prev_hash = Row N-1's row_hash, forming a
        # linked list.
        assert rows[0].prev_hash is None
        assert rows[1].prev_hash == rows[0].row_hash
        assert rows[2].prev_hash == rows[1].row_hash

    def test_chain_verifies(self, db_session: Session) -> None:
        with audit_chain_tampering(db_session):
            db_session.query(AuditLog).delete()
        db_session.commit()
        for i in range(5):
            _emit(db_session, f"t.{i}")
        result = verify_chain(db_session)
        assert result.ok is True
        assert result.total_rows == 5
        assert result.verified_rows == 5
        assert result.first_tamper_id is None

    def test_tenant_scope_is_stamped_before_hashing(self, db_session: Session) -> None:
        with audit_chain_tampering(db_session):
            db_session.query(AuditLog).delete()
        db_session.commit()
        tenant_id = uuid.uuid4()

        with tenant_scope(tenant_id):
            _emit(db_session, "t.tenanted")

        row = db_session.scalars(select(AuditLog)).one()
        assert row.tenant_id == tenant_id
        assert compute_row_hash(row.prev_hash, row) == row.row_hash
        assert verify_chain(db_session).ok is True

    def test_actor_identity_snapshot_has_no_destructive_foreign_key(self) -> None:
        actor_column = AuditLog.__table__.c.actor_user_id
        assert not actor_column.foreign_keys

    def test_append_timestamp_moves_after_existing_chain_head(self, db_session: Session) -> None:
        with audit_chain_tampering(db_session):
            db_session.query(AuditLog).delete()
        db_session.commit()

        head = AuditLog(
            id=uuid.uuid4(),
            created_at=datetime.now(timezone.utc) + timedelta(minutes=5),
            updated_at=datetime.now(timezone.utc) + timedelta(minutes=5),
            event_type="t.head",
            outcome="success",
            details={},
        )
        head.prev_hash = None
        head.row_hash = compute_row_hash(None, head)
        db_session.add(head)
        db_session.commit()

        _emit(db_session, "t.after-head")

        rows = list(
            db_session.scalars(
                select(AuditLog).order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
            ).all()
        )
        assert len(rows) == 2
        assert rows[1].created_at > rows[0].created_at
        assert rows[1].prev_hash == rows[0].row_hash


class TestTamperDetection:
    def test_detects_payload_mutation(self, db_session: Session) -> None:
        """Changing details on a committed row invalidates its
        ``row_hash``; verify_chain catches the tamper."""
        with audit_chain_tampering(db_session):
            db_session.query(AuditLog).delete()
        db_session.commit()
        for i in range(3):
            _emit(db_session, f"t.{i}")

        # Tamper: mutate the middle row's details.
        middle = list(
            db_session.scalars(
                select(AuditLog).order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
            ).all()
        )[1]
        with audit_chain_tampering(db_session):
            middle.details = {"tampered": "by-attacker"}
            db_session.add(middle)
            db_session.commit()

        result = verify_chain(db_session)
        assert result.ok is False
        assert result.first_tamper_id == middle.id
        assert "row_hash mismatch" in (result.first_tamper_reason or "")

    def test_detects_row_deletion(self, db_session: Session) -> None:
        """Deleting a committed row leaves a prev_hash gap in
        the subsequent row — verify_chain catches it."""
        with audit_chain_tampering(db_session):
            db_session.query(AuditLog).delete()
        db_session.commit()
        for i in range(3):
            _emit(db_session, f"t.{i}")
        rows = list(
            db_session.scalars(
                select(AuditLog).order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
            ).all()
        )
        middle = rows[1]
        with audit_chain_tampering(db_session):
            db_session.delete(middle)
            db_session.commit()
        result = verify_chain(db_session)
        assert result.ok is False
        # The surviving-after row is the first to disagree
        # (expected prev_hash = row 0's hash, stored =
        # deleted-row 1's hash that no longer exists in chain).
        assert result.first_tamper_id == rows[2].id
        assert "prev_hash mismatch" in (result.first_tamper_reason or "")

    def test_detects_inserted_forgery(self, db_session: Session) -> None:
        """A forged row (inserted directly via SQL with any
        hash value) breaks the next link."""
        with audit_chain_tampering(db_session):
            db_session.query(AuditLog).delete()
        db_session.commit()
        _emit(db_session, "t.a")
        _emit(db_session, "t.c")
        # Forge a row between the two, with a plausible-looking
        # hash that does NOT actually chain correctly.
        import datetime as _dt

        rows_before = list(
            db_session.scalars(
                select(AuditLog).order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
            ).all()
        )
        forged = AuditLog(
            event_type="t.FORGED",
            outcome="success",
            details={},
            prev_hash="0" * 64,
            row_hash="f" * 64,
            # Insert with a timestamp between row 0 and row 1 to
            # be picked up in the ordered walk.
            created_at=(rows_before[0].created_at + _dt.timedelta(microseconds=1)),
        )
        db_session.add(forged)
        db_session.commit()

        result = verify_chain(db_session)
        assert result.ok is False
        assert result.first_tamper_id == forged.id
        assert "prev_hash mismatch" in (result.first_tamper_reason or "")


class TestComputeRowHash:
    def test_null_prev_hash_still_deterministic(self) -> None:
        row = AuditLog(
            id=uuid.UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"),
            event_type="t",
            outcome="success",
            details={},
        )
        h1 = compute_row_hash(None, row)
        h2 = compute_row_hash(None, row)
        assert h1 == h2
        assert len(h1) == 64

    def test_changing_prev_hash_shifts_output(self) -> None:
        row = AuditLog(
            id=uuid.uuid4(),
            event_type="t",
            outcome="success",
            details={},
        )
        h_null = compute_row_hash(None, row)
        h_a = compute_row_hash("a" * 64, row)
        h_b = compute_row_hash("b" * 64, row)
        assert h_null != h_a
        assert h_a != h_b
