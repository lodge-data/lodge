"""Integration tests for share links."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.integration.apps.asset_share_links_helpers import *  # noqa: F403


# ---------------------------------------------------------------------------
# share-link audit events
# ---------------------------------------------------------------------------


class TestShareAccessAudit:
    """Every share-link lifecycle action — issue, redeem
    success, redeem failure, revoke — emits an audit row under the
    ``share_access`` category. Operators reconstruct "who saw what
    when" and spot brute-force attempts without grepping raw logs.

    The token plaintext is NEVER recorded; details carries a short
    prefix that identifies the link without giving anyone a
    re-redeemable secret.
    """

    def _public_app(self) -> FastAPI:
        app = FastAPI()
        app.include_router(share_links_public_router, prefix="/api")
        return app

    def _audit_events(self, session: Session, *event_types: str) -> list:
        from sqlmodel import col, select

        from backend.models.audit.logs import AuditLog

        return list(
            session.scalars(
                select(AuditLog)
                .where(col(AuditLog.event_type).in_(event_types))
                .order_by(col(AuditLog.created_at))
            ).all()
        )

    def test_issue_emits_audit_event(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = _seed_publication(db_session, project)
        token = _current_tenant_id.set(uuid.uuid4())
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.post(
                "/api/share-links",
                json={"asset_kind": "published_dataset", "asset_id": str(pub.id)},
            )
            assert res.status_code == 201
            link_id = res.json()["id"]
        finally:
            _current_tenant_id.reset(token)

        events = self._audit_events(db_session, "share.link.issued")
        assert len(events) == 1
        e = events[0]
        assert e.outcome == "success"
        assert e.target_type == "published_dataset"
        assert e.target_id == str(pub.id)
        assert e.details["share_link_id"] == link_id
        assert e.details["has_password"] is False

    def test_revoke_emits_audit_event(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = _seed_publication(db_session, project)
        tenant_id = uuid.uuid4()
        token = _current_tenant_id.set(tenant_id)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            issued = issue_share_link(
                db_session,
                asset_kind="published_dataset",
                asset_id=pub.id,
                tenant_id=tenant_id,
            )
            db_session.commit()
            res = client.delete(f"/api/share-links/{issued.id}")
            assert res.status_code == 204
        finally:
            _current_tenant_id.reset(token)

        events = self._audit_events(db_session, "share.link.revoked")
        assert len(events) == 1
        e = events[0]
        assert e.outcome == "success"
        assert e.target_id == str(pub.id)
        assert e.details["share_link_id"] == str(issued.id)

    def test_redeem_success_emits_audit_event(self, db_session: Session, project: Project) -> None:
        pub = _seed_publication(db_session, project)
        issued = issue_share_link(db_session, asset_kind="published_dataset", asset_id=pub.id)
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(self._public_app())
        res = client.get(f"/api/share-links/{issued.plaintext}")
        assert res.status_code == 200

        events = self._audit_events(db_session, "share.link.redeemed")
        assert len(events) == 1
        e = events[0]
        assert e.outcome == "success"
        assert e.target_type == "published_dataset"
        assert e.target_id == str(pub.id)
        assert e.details["share_link_id"] == str(issued.id)
        # The token plaintext must NEVER appear; only a short prefix
        # for correlation. Anti-leak guard.
        assert issued.plaintext not in str(e.details)
        assert e.details["token_prefix"].startswith("exsh_")

    def test_redeem_unknown_token_emits_failure_event(self, db_session: Session) -> None:
        _bind_session(db_session)
        client = TestClient(self._public_app())
        bogus_token = "exsh_" + ("a" * 48)
        res = client.get(f"/api/share-links/{bogus_token}")
        assert res.status_code == 404

        events = self._audit_events(db_session, "share.link.redeem_failed")
        assert len(events) == 1
        e = events[0]
        assert e.outcome == "failure"
        # Unknown token: no link bound, so target fields are null.
        assert e.target_id is None
        assert "token_prefix" in e.details

    def test_redeem_wrong_password_emits_failure_event(
        self, db_session: Session, project: Project
    ) -> None:
        """Bad-password redeems are the brute-force signal an
        operator most needs — pin that the failure event emits and
        carries the bad_password reason for downstream detection."""
        pub = _seed_publication(db_session, project)
        issued = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            password="correct horse battery staple",
        )
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(self._public_app())
        res = client.get(
            f"/api/share-links/{issued.plaintext}",
            headers={"X-Share-Password": "wrong"},
        )
        assert res.status_code == 401

        events = self._audit_events(db_session, "share.link.redeem_failed")
        assert len(events) == 1
        e = events[0]
        assert e.outcome == "failure"
        assert e.details["reason"] == "bad_password"
        # The brute-force signal: operators need to group bad-password
        # attempts BY LINK to spot the hammer. Pin target_id +
        # share_link_id on this code path so a future regression
        # that drops the link from ShareWrongPasswordError surfaces.
        assert e.target_type == "published_dataset"
        assert e.target_id == str(pub.id)
        assert e.details["share_link_id"] == str(issued.id)
