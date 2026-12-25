"""Integration test for /api/admin/audit/verify."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.ops.audit_log import record_event
from backend.models.audit.logs import AuditLog
from backend.tests.support.audit_chain_tampering import audit_chain_tampering

pytestmark = pytest.mark.integration


class TestAuditChainVerify:
    def test_verify_returns_ok_on_clean_chain(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        # A clean DB has a zero-length chain → trivially verified.
        # But admin_client itself has emitted login events into
        # audit_log during fixture setup, so we just assert ok.
        res = admin_client.get("/api/admin/audit/verify")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["ok"] is True
        assert body["first_tamper_id"] is None
        assert body["verified_rows"] == body["total_rows"]

    def test_verify_catches_tamper(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        # Append a fresh row, then tamper its details bypassing
        # the record_event write path (simulating an SQL-level
        # attacker with DB access).
        record_event(
            session=db_session,
            event_type="t.to-tamper",
            actor_email="audit-tamper-test@local",
        )
        row = db_session.scalars(
            select(AuditLog)
            .where(AuditLog.event_type == "t.to-tamper")
            .order_by(AuditLog.created_at.desc())
        ).first()
        assert row is not None
        with audit_chain_tampering(db_session):
            row.details = {"tampered": True}
            db_session.add(row)
            db_session.commit()

        res = admin_client.get("/api/admin/audit/verify")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["ok"] is False
        assert body["first_tamper_reason"] is not None

    def test_verify_requires_admin(self, user_client: TestClient) -> None:
        res = user_client.get("/api/admin/audit/verify")
        assert res.status_code in (401, 403)
