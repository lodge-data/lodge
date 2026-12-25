"""Integration tests for the audit-chain verification job + report."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ops.tasks.compliance.audit_chain_verify import (
    run_audit_chain_verification,
)
from backend.models.access.users import User
from backend.models.audit.chain_verifications import (
    SOURCE_SCHEDULED,
    STATUS_TAMPERED,
    STATUS_VERIFIED,
    AuditChainVerification,
)
from backend.models.audit.logs import AuditLog
from backend.tests.support.audit_chain_tampering import audit_chain_tampering

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _wipe(db_session: Session):
    """Each test starts with a clean audit_log + verification
    table so per-case fixtures install their own rows without
    leaking."""
    with audit_chain_tampering(db_session):
        for table in ("audit_log", "audit_chain_verifications"):
            db_session.execute(text(f"DELETE FROM {table}"))
        db_session.commit()


def _seed_chain(db_session: Session, admin_user: User, *, count: int = 3) -> list[AuditLog]:
    """Insert a small, self-consistent audit chain via record_event
    so the row hashes match the canonicalization the verifier
    uses."""
    from backend.core.ops.audit_log import record_event

    rows: list[AuditLog] = []
    for i in range(count):
        record_event(
            session=db_session,
            event_type=f"test.event.{i}",
            actor=None,
            actor_email=admin_user.email,
            target_type="test",
            target_id=f"row-{i}",
        )
    db_session.commit()
    rows = list(
        db_session.scalars(
            __import__("sqlmodel")
            .select(AuditLog)
            .order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
        ).all()
    )
    return rows


class TestRunVerification:
    def test_clean_chain_records_verified(self, db_session: Session, admin_user: User) -> None:
        _seed_chain(db_session, admin_user, count=5)
        row = run_audit_chain_verification(db_session)
        assert row.status == STATUS_VERIFIED
        assert row.total_rows == 5
        assert row.verified_rows == 5
        assert row.first_tamper_id is None
        assert row.source == SOURCE_SCHEDULED

    def test_tampered_chain_records_first_divergence(
        self, db_session: Session, admin_user: User
    ) -> None:
        rows = _seed_chain(db_session, admin_user, count=4)
        # Mutate row 2's row_hash directly to simulate
        # tampering. The verifier should detect at row 2 (or
        # whichever the next row references).
        target = rows[2]
        with audit_chain_tampering(db_session):
            db_session.execute(
                text("UPDATE audit_log SET row_hash = :h WHERE id = :id"),
                {"h": "0" * 64, "id": str(target.id)},
            )
            db_session.commit()

        row = run_audit_chain_verification(db_session)
        assert row.status == STATUS_TAMPERED
        assert row.first_tamper_id is not None
        # Either row 2 itself fails its own row_hash recompute,
        # or row 3 fails its prev_hash check — both are valid
        # detection points. Just confirm the divergence pointer
        # is one of those rows.
        assert row.first_tamper_id in {rows[2].id, rows[3].id}

    def test_empty_chain_verified(self, db_session: Session) -> None:
        # No audit rows — the chain is trivially verified.
        row = run_audit_chain_verification(db_session)
        assert row.status == STATUS_VERIFIED
        assert row.total_rows == 0


class TestEndpoint:
    def test_unauthenticated_rejected(self, client: TestClient) -> None:
        res = client.get("/api/admin/audit-chain/verifications")
        assert res.status_code in (401, 403)

    def test_non_admin_rejected(self, user_client: TestClient) -> None:
        res = user_client.get("/api/admin/audit-chain/verifications")
        assert res.status_code == 403

    def test_list_returns_recent(self, admin_client: TestClient, db_session: Session) -> None:
        # Insert a fixture row so the list isn't empty.
        row = AuditChainVerification(
            started_at=datetime.now(timezone.utc),
            finished_at=datetime.now(timezone.utc),
            status=STATUS_VERIFIED,
            total_rows=10,
            verified_rows=10,
            duration_ms=42,
            source=SOURCE_SCHEDULED,
        )
        db_session.add(row)
        db_session.commit()

        res = admin_client.get("/api/admin/audit-chain/verifications")
        assert res.status_code == 200
        body = res.json()
        ids = [v["id"] for v in body["verifications"]]
        assert str(row.id) in ids

    def test_post_triggers_synchronous_verification(
        self, admin_client: TestClient, db_session: Session, admin_user: User
    ) -> None:
        _seed_chain(db_session, admin_user, count=3)

        res = admin_client.post("/api/admin/audit-chain/verifications")
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["status"] == STATUS_VERIFIED
        assert body["total_rows"] == 3
        # source=manual since this was POST-triggered.
        assert body["source"] == "manual"
