"""Integration tests for GET /api/admin/compliance/evidence."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.audit.logs import AuditLog

pytestmark = pytest.mark.integration


class TestEvidenceEndpoint:
    def test_admin_happy_path(self, admin_client: TestClient) -> None:
        res = admin_client.get("/api/admin/compliance/evidence")
        assert res.status_code == 200, res.text
        body = res.json()
        # Pin the high-level shape; unit tests cover subsection
        # field sets in detail.
        for key in (
            "collected_at",
            "audit_chain",
            "retention",
            "object_storage",
            "secrets",
            "auth",
            "observability",
        ):
            assert key in body
        assert isinstance(body["audit_chain"]["verified"], bool)
        assert body["audit_chain"]["status"] in {"verified", "tampered", "error"}
        assert isinstance(body["retention"]["policy_count"], int)
        assert isinstance(body["auth"]["api_key_active_count"], int)

    def test_non_admin_rejected(self, user_client: TestClient) -> None:
        res = user_client.get("/api/admin/compliance/evidence")
        assert res.status_code in (401, 403)

    def test_unauthenticated_rejected(self, client: TestClient) -> None:
        res = client.get("/api/admin/compliance/evidence")
        assert res.status_code == 401

    def test_emits_audit_event(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        """Every evidence poll must land an audit event so
        auditors can verify "someone actually collected
        evidence on a regular cadence." Missing audit on this
        endpoint would be compliance-ironic."""
        admin_client.get("/api/admin/compliance/evidence")
        rows = list(
            db_session.scalars(
                select(AuditLog).where(AuditLog.event_type == "admin.soc2.evidence")
            ).all()
        )
        assert len(rows) >= 1
        last = rows[-1]
        assert last.outcome == "success"
        assert "audit_chain_verified" in last.details
        # Invariant — audit row is hash-chained.
        assert last.row_hash is not None
        assert len(last.row_hash) == 64

    def test_no_unbounded_secrets_leak(self, admin_client: TestClient) -> None:
        """The response is boolean feature-flags + aggregate
        counters. A regression that accidentally added a
        secret (API key, DB URL, encryption key) would be
        caught by grepping the serialized JSON for tell-tale
        patterns."""
        import json

        res = admin_client.get("/api/admin/compliance/evidence")
        body_json = json.dumps(res.json())
        # No raw credentials anywhere in the response
        assert "postgres://" not in body_json
        assert "postgresql://" not in body_json
        assert "redis://" not in body_json
        # No obvious bearer-key shapes
        assert "exk_" not in body_json
        # No Fernet token prefix
        assert "gAAAA" not in body_json
