"""Integration tests for ``POST /api/auth/me/sessions/revoke-all``."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.audit.logs import AuditLog

pytestmark = pytest.mark.integration


class TestSelfRevokeEndpoint:
    def test_returns_204_for_authed_caller(
        self, admin_client: TestClient, admin_user: User
    ) -> None:
        # Endpoint shape: POST + 204 on success.
        res = admin_client.post("/api/auth/me/sessions/revoke-all")
        assert res.status_code == 204

    def test_unauthed_caller_rejected(self, client: TestClient) -> None:
        # No auth cookies / bearer; the endpoint is a user-self
        # operation; an anonymous caller has nothing to revoke.
        res = client.post("/api/auth/me/sessions/revoke-all")
        assert res.status_code in (401, 403)

    def test_clears_auth_cookies(self, admin_client: TestClient, admin_user: User) -> None:
        # The endpoint clears access_token + refresh_token cookies on
        # the response so the browser stops sending now-invalid
        # tokens. The user explicitly opted in to "log me out
        # everywhere"; saving them the next-request-401 round trip
        # is the right UX.
        res = admin_client.post("/api/auth/me/sessions/revoke-all")
        assert res.status_code == 204
        cookies = res.headers.get_list("set-cookie")
        joined = " ".join(cookies).lower()
        assert "access_token=" in joined
        assert "refresh_token=" in joined

    def test_emits_audit_event_with_self_reason(
        self,
        admin_client: TestClient,
        admin_user: User,
        db_session: Session,
    ) -> None:
        # Audit row lands with event_type=admin.user.revoke_sessions
        # and details.reason="self" so SOC2 reviewers can distinguish
        # admin-initiated revocations from user-self ones.
        before = db_session.exec(
            select(AuditLog).where(
                AuditLog.event_type == "admin.user.revoke_sessions",
                AuditLog.actor_email == admin_user.email,
            )
        ).all()
        before_ids = {r.id for r in before}
        res = admin_client.post("/api/auth/me/sessions/revoke-all")
        assert res.status_code == 204
        after = db_session.exec(
            select(AuditLog).where(
                AuditLog.event_type == "admin.user.revoke_sessions",
                AuditLog.actor_email == admin_user.email,
            )
        ).all()
        new_rows = [r for r in after if r.id not in before_ids]
        assert len(new_rows) == 1
        row = new_rows[0]
        assert row.target_type == "user"
        assert row.target_id == str(admin_user.id)
        assert row.actor_email == admin_user.email
        assert (row.details or {}).get("reason") == "self"


# Direct probe of the Redis watermark mixing async + TestClient
# fixtures hits an asyncio event-loop-binding error with the shared
# fakeredis fixture. The endpoint just calls
# ``revoke_all_sessions_for_user`` which has its own dedicated
# coverage in ``backend/tests/unit/access/test_session_controls.py``
# (``test_token_rejected_after_revoke_all`` proves the watermark
# fires correctly post-call). The audit-event assertion above is
# sufficient to prove the endpoint reached the revoke path.
