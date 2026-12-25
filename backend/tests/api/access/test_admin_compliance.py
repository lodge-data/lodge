"""Integration tests for /api/admin/compliance/users/{id}/export."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.audit.logs import AuditLog
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


class TestUserExportEndpoint:
    def test_happy_path(
        self,
        admin_client: TestClient,
        db_session: Session,
        normal_user,
    ) -> None:
        # Give the user a project so the bundle has at least
        # one non-trivial section.
        db_session.add(Project(name="export-probe", owner_id=normal_user.id))
        db_session.commit()

        res = admin_client.get(f"/api/admin/compliance/users/{normal_user.id}/export")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["user_id"] == str(normal_user.id)
        assert "manifest_version" in body
        assert body["sections"]["user"]["count"] == 1
        assert body["sections"]["owned_projects"]["count"] == 1
        # Contains the expected row content.
        assert body["sections"]["owned_projects"]["rows"][0]["name"] == "export-probe"
        # Not-truncated on a small user.
        assert body["truncated_any"] is False

    def test_missing_user_is_404(self, admin_client: TestClient) -> None:
        res = admin_client.get(f"/api/admin/compliance/users/{uuid.uuid4()}/export")
        assert res.status_code == 404

    def test_non_admin_rejected(self, user_client: TestClient, normal_user) -> None:
        res = user_client.get(f"/api/admin/compliance/users/{normal_user.id}/export")
        assert res.status_code in (401, 403)

    def test_export_emits_audit_event(
        self,
        admin_client: TestClient,
        db_session: Session,
        normal_user,
    ) -> None:
        """Every export must leave a trail in audit_log — the
        audit hash chain then ensures that trail is tamper-
        evident. Without this we'd have a compliance-ironic
        tool: a GDPR export with no record of who ran it."""
        admin_client.get(f"/api/admin/compliance/users/{normal_user.id}/export")
        stmt = select(AuditLog).where(
            AuditLog.event_type == "admin.gdpr.export",
            AuditLog.target_id == str(normal_user.id),
        )
        rows = list(db_session.scalars(stmt).all())
        assert len(rows) >= 1
        last = rows[-1]
        assert last.outcome == "success"
        assert isinstance(last.details, dict)
        assert "sections" in last.details
        # Invariant: the audit row itself now has a
        # populated row_hash.
        assert last.row_hash is not None
        assert len(last.row_hash) == 64

    def test_truncated_flag_surfaces(
        self,
        admin_client: TestClient,
        db_session: Session,
        normal_user,
    ) -> None:
        # With max_rows_per_table=1, any section that has > 1
        # row trips truncated_any. Seed 2 projects.
        db_session.add(Project(name="a", owner_id=normal_user.id))
        db_session.add(Project(name="b", owner_id=normal_user.id))
        db_session.commit()
        res = admin_client.get(
            f"/api/admin/compliance/users/{normal_user.id}/export?max_rows_per_table=1"
        )
        assert res.status_code == 200
        body = res.json()
        assert body["truncated_any"] is True
        assert body["sections"]["owned_projects"]["truncated"] is True
        assert body["sections"]["owned_projects"]["count"] == 1


class TestEraseEndpoint:
    """GDPR Article 17 erasure."""

    def test_erase_dry_run_preview_does_not_mutate(
        self,
        admin_client: TestClient,
        db_session: Session,
        normal_user,
    ) -> None:
        from backend.models.access.api_keys import ApiKey
        from backend.models.access.users import User

        db_session.add(
            ApiKey(
                user_id=normal_user.id,
                name="pre-erase",
                key_hash="e" * 64,
                key_prefix="exk_eras",
                created_by=normal_user.id,
            )
        )
        db_session.commit()
        res = admin_client.post(f"/api/admin/compliance/users/{normal_user.id}/erase")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["dry_run"] is True
        api_keys = [s for s in body["sections"] if s["label"] == "api_keys"]
        assert len(api_keys) == 1
        assert api_keys[0]["rows_affected"] == 1
        assert api_keys[0]["strategy"] == "delete"
        assert "audit_entries_as_actor" in body["retained_sections"]
        # DB state unchanged.
        db_session.expire_all()
        assert db_session.get(User, normal_user.id) is not None
        assert (
            len(
                list(
                    db_session.scalars(select(ApiKey).where(ApiKey.user_id == normal_user.id)).all()
                )
            )
            == 1
        )

    def test_erase_executes_when_dry_run_false(
        self,
        admin_client: TestClient,
        db_session: Session,
        normal_user,
        admin_user,
    ) -> None:
        from backend.models.access.api_keys import ApiKey
        from backend.models.access.users import User

        db_session.add(Project(name="reassign-me", owner_id=normal_user.id))
        db_session.add(
            ApiKey(
                user_id=normal_user.id,
                name="zap-me",
                key_hash="z" * 64,
                key_prefix="exk_zap0",
                created_by=normal_user.id,
            )
        )
        db_session.commit()
        res = admin_client.post(
            f"/api/admin/compliance/users/{normal_user.id}/erase"
            f"?dry_run=false&heir_user_id={admin_user.id}"
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["dry_run"] is False
        assert body["user_row_deleted"] is True
        db_session.expire_all()
        # User row persists as a tombstone (PII scrubbed). See
        # erase_user_data docstring — raw DELETE would cascade
        # SET NULL on audit_log.actor_user_id and break the
        # hash chain.
        tombstone = db_session.get(User, normal_user.id)
        assert tombstone is not None
        assert tombstone.email.startswith("erased-")
        assert tombstone.is_active is False
        assert (
            len(
                list(
                    db_session.scalars(select(ApiKey).where(ApiKey.user_id == normal_user.id)).all()
                )
            )
            == 0
        )
        proj = list(db_session.scalars(select(Project).where(Project.name == "reassign-me")).all())
        assert len(proj) == 1
        assert proj[0].owner_id == admin_user.id
        # Audit event landed in the hash chain.
        erasure_rows = list(
            db_session.scalars(
                select(AuditLog).where(
                    AuditLog.event_type == "admin.gdpr.erasure",
                    AuditLog.target_id == str(normal_user.id),
                )
            ).all()
        )
        assert len(erasure_rows) == 1
        assert erasure_rows[0].row_hash is not None
        assert len(erasure_rows[0].row_hash) == 64

    def test_erase_requires_heir_when_reassign_needed(
        self,
        admin_client: TestClient,
        db_session: Session,
        normal_user,
    ) -> None:
        db_session.add(Project(name="needs-heir", owner_id=normal_user.id))
        db_session.commit()
        res = admin_client.post(f"/api/admin/compliance/users/{normal_user.id}/erase?dry_run=false")
        assert res.status_code == 400
        assert "heir_user_id" in res.json()["detail"]

    def test_erase_rejects_non_admin_heir(
        self,
        admin_client: TestClient,
        db_session: Session,
        normal_user,
    ) -> None:
        from backend.models.access.users import User

        db_session.add(Project(name="needs-admin-heir", owner_id=normal_user.id))
        non_admin = User(
            email="non-admin-heir@t.local",
            display_name="X",
            hashed_password="x",
            is_active=True,
            is_admin=False,
        )
        db_session.add(non_admin)
        db_session.commit()
        res = admin_client.post(
            f"/api/admin/compliance/users/{normal_user.id}/erase"
            f"?dry_run=false&heir_user_id={non_admin.id}"
        )
        assert res.status_code == 400
        assert "admin" in res.json()["detail"]

    def test_erase_self_forbidden(
        self,
        admin_client: TestClient,
        admin_user,
    ) -> None:
        res = admin_client.post(f"/api/admin/compliance/users/{admin_user.id}/erase?dry_run=false")
        assert res.status_code == 400
        assert "yourself" in res.json()["detail"]

    def test_erase_missing_user_is_404(self, admin_client: TestClient) -> None:
        res = admin_client.post(f"/api/admin/compliance/users/{uuid.uuid4()}/erase")
        assert res.status_code == 404

    def test_erase_non_admin_rejected(self, user_client: TestClient, normal_user) -> None:
        res = user_client.post(f"/api/admin/compliance/users/{normal_user.id}/erase")
        assert res.status_code in (401, 403)

    def test_erase_preserves_audit_chain(
        self,
        admin_client: TestClient,
        db_session: Session,
        normal_user,
        admin_user,
    ) -> None:
        """Regression guard: the audit row emitted by erase
        must chain correctly onto whatever preceded it. A bug
        where the erase endpoint forgot to call
        ``compute_row_hash`` (or used wrong ``prev_hash``)
        would leave the chain broken. This test exercises the
        whole flow and asserts verify passes.

        NOTE: depends on a clean chain at test-start. The
        conftest audit rows produced during fixture setup are
        themselves hash-chained, so we only need
        to confirm ``erase`` doesn't break it.
        """
        from backend.core.ops.audit_chain import verify_chain

        db_session.add(Project(name="chain-probe", owner_id=normal_user.id))
        db_session.commit()
        res = admin_client.post(
            f"/api/admin/compliance/users/{normal_user.id}/erase"
            f"?dry_run=false&heir_user_id={admin_user.id}"
        )
        assert res.status_code == 200, res.text

        # Verify the chain from top of DB. If this fails with
        # first_tamper_id pointing at the fresh admin.gdpr.erasure
        # row, then erase emitted an audit row with a wrong hash.
        result = verify_chain(db_session)
        assert result.ok, (
            f"erase broke the audit chain at {result.first_tamper_id}: {result.first_tamper_reason}"
        )
