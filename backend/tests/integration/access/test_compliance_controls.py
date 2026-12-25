"""Integration tests for the SOC2 control rollup.

Covers the per-control aggregator + the admin endpoint that
serves it. Tests intentionally exercise the boundary cases the
auditor will care about: empty deployment, fresh evidence, stale
evidence, tampered chain, disabled scheduler.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.config import settings
from backend.enterprise.compliance.controls import (
    STATUS_DEGRADED,
    STATUS_IMPLEMENTED,
    STATUS_MANUAL_ATTESTATION,
    STATUS_NOT_IMPLEMENTED,
    collect_controls,
)
from backend.models.audit.chain_verifications import (
    SOURCE_SCHEDULED,
    STATUS_TAMPERED,
    STATUS_VERIFIED,
    AuditChainVerification,
)
from backend.models.operations.object_storage_restore_drills import (
    STATUS_SUCCESS as OBJ_DRILL_SUCCESS,
)
from backend.models.operations.object_storage_restore_drills import (
    ObjectStorageRestoreDrill,
)
from backend.models.operations.pitr_restore_drills import (
    STATUS_SUCCESS as PITR_DRILL_SUCCESS,
)
from backend.models.operations.pitr_restore_drills import (
    PitrRestoreDrill,
)
from backend.models.operations.synthetic_probe_results import (
    STATUS_FAILED,
    STATUS_OK,
    SyntheticProbeResult,
)
from backend.models.operations.walg_base_backups import (
    SOURCE_SCHEDULED as WALG_SOURCE_SCHEDULED,
)
from backend.models.operations.walg_base_backups import (
    STATUS_SUCCESS as WALG_SUCCESS,
)
from backend.models.operations.walg_base_backups import (
    WalgBaseBackup,
)
from backend.models.tenants.exports import (
    STATUS_SUCCESS as TENANT_EXPORT_SUCCESS,
)
from backend.models.tenants.exports import (
    TenantExport,
)

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _wipe(db_session: Session):
    """Start each test with a clean evidence-source slate so a
    prior test's WAL-G row doesn't leak into the next test's
    "no backups" assertion."""
    for table in (
        "audit_chain_verifications",
        "synthetic_probe_results",
        "walg_base_backups",
        "pitr_restore_drills",
        "object_storage_restore_drills",
        "tenant_exports",
    ):
        db_session.execute(text(f"DELETE FROM {table}"))
    db_session.commit()


def _by_id(controls: list[dict], control_id: str) -> dict:
    for c in controls:
        if c["id"] == control_id:
            return c
    pytest.fail(f"control {control_id!r} missing from rollup")


class TestControlsAggregator:
    def test_empty_deployment(self, db_session: Session) -> None:
        """No evidence sources populated — backup, drill, audit-chain
        controls land in not_implemented; secrets-encryption stays
        implemented (always-wired); manual_attestation stays as is."""
        report = collect_controls(db_session)
        payload = report.to_dict()
        ids_by_status: dict[str, list[str]] = {}
        for c in payload["controls"]:
            ids_by_status.setdefault(c["status"], []).append(c["id"])

        # Always-wired controls
        assert "cc6_7_encryption_secrets" in ids_by_status[STATUS_IMPLEMENTED]
        # Operator-only
        assert "cc6_7_encryption_in_transit" in ids_by_status[STATUS_MANUAL_ATTESTATION]
        assert "cc8_1_change_management" in ids_by_status[STATUS_MANUAL_ATTESTATION]
        # Drilling-required controls without history
        assert "a1_2_base_backups" in ids_by_status[STATUS_NOT_IMPLEMENTED]
        assert "a1_3_pitr_drill" in ids_by_status[STATUS_NOT_IMPLEMENTED]
        assert "a1_3_object_storage_drill" in ids_by_status[STATUS_NOT_IMPLEMENTED]

    def test_saml_sso_satisfies_authentication_control(
        self,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(settings, "oidc_enabled", False)
        monkeypatch.setattr(settings, "saml_enabled", True)
        monkeypatch.setattr(settings, "scim_auth_token", "configured")

        payload = collect_controls(db_session).to_dict()
        ctrl = _by_id(payload["controls"], "cc6_1_authentication")

        assert ctrl["status"] == STATUS_IMPLEMENTED
        assert ctrl["evidence"]["oidc_enabled"] is False
        assert ctrl["evidence"]["saml_enabled"] is True
        assert ctrl["evidence"]["scim_enabled"] is True

    def test_fresh_audit_chain_verification(self, db_session: Session) -> None:
        now = datetime.now(timezone.utc)
        row = AuditChainVerification(
            started_at=now - timedelta(minutes=5),
            finished_at=now,
            status=STATUS_VERIFIED,
            total_rows=42,
            verified_rows=42,
            duration_ms=12,
            source=SOURCE_SCHEDULED,
        )
        db_session.add(row)
        db_session.commit()

        payload = collect_controls(db_session).to_dict()
        ctrl = _by_id(payload["controls"], "cc7_2_audit_chain_integrity")
        assert ctrl["status"] == STATUS_IMPLEMENTED
        assert ctrl["evidence"]["last_verification_total_rows"] == 42
        assert ctrl["last_evidence_at"] is not None

    def test_stale_audit_chain_verification(self, db_session: Session) -> None:
        """Verified but older than the freshness window — degraded."""
        old = datetime.now(timezone.utc) - timedelta(days=2)
        row = AuditChainVerification(
            started_at=old,
            finished_at=old,
            status=STATUS_VERIFIED,
            total_rows=1,
            verified_rows=1,
            duration_ms=1,
            source=SOURCE_SCHEDULED,
        )
        db_session.add(row)
        db_session.commit()

        payload = collect_controls(db_session).to_dict()
        ctrl = _by_id(payload["controls"], "cc7_2_audit_chain_integrity")
        assert ctrl["status"] == STATUS_DEGRADED

    def test_tampered_audit_chain(self, db_session: Session) -> None:
        """A tamper finding always degrades the control even if the
        run completed seconds ago — operator must investigate."""
        now = datetime.now(timezone.utc)
        row = AuditChainVerification(
            started_at=now,
            finished_at=now,
            status=STATUS_TAMPERED,
            total_rows=10,
            verified_rows=3,
            first_tamper_id=None,
            first_tamper_reason="row 4 prev_hash mismatch",
            duration_ms=8,
            source=SOURCE_SCHEDULED,
        )
        db_session.add(row)
        db_session.commit()

        payload = collect_controls(db_session).to_dict()
        ctrl = _by_id(payload["controls"], "cc7_2_audit_chain_integrity")
        assert ctrl["status"] == STATUS_DEGRADED
        assert ctrl["evidence"]["last_verification_status"] == STATUS_TAMPERED
        assert "row 4 prev_hash mismatch" in (ctrl["evidence"]["first_tamper_reason"] or "")

    def test_synthetic_probes_high_pass_rate(self, db_session: Session) -> None:
        now = datetime.now(timezone.utc)
        for _ in range(19):
            db_session.add(
                SyntheticProbeResult(
                    probe_name="db_connectivity",
                    started_at=now - timedelta(minutes=5),
                    finished_at=now,
                    status=STATUS_OK,
                    duration_ms=12,
                )
            )
        db_session.add(
            SyntheticProbeResult(
                probe_name="db_connectivity",
                started_at=now - timedelta(minutes=5),
                finished_at=now,
                status=STATUS_FAILED,
                duration_ms=12,
                error_text="connection refused",
            )
        )
        db_session.commit()

        payload = collect_controls(db_session).to_dict()
        ctrl = _by_id(payload["controls"], "cc7_1_synthetic_monitoring")
        assert ctrl["status"] == STATUS_IMPLEMENTED
        assert ctrl["evidence"]["ok_24h"] == 19
        assert ctrl["evidence"]["results_24h"] == 20

    def test_synthetic_probes_failing_rate(self, db_session: Session) -> None:
        now = datetime.now(timezone.utc)
        # 50% pass — well below the 95% threshold.
        for ok in (True, False) * 5:
            db_session.add(
                SyntheticProbeResult(
                    probe_name="db_connectivity",
                    started_at=now - timedelta(minutes=5),
                    finished_at=now,
                    status=STATUS_OK if ok else STATUS_FAILED,
                    duration_ms=12,
                )
            )
        db_session.commit()

        payload = collect_controls(db_session).to_dict()
        ctrl = _by_id(payload["controls"], "cc7_1_synthetic_monitoring")
        assert ctrl["status"] == STATUS_DEGRADED

    def test_recent_walg_backup(self, db_session: Session) -> None:
        now = datetime.now(timezone.utc)
        db_session.add(
            WalgBaseBackup(
                started_at=now - timedelta(hours=2),
                finished_at=now - timedelta(hours=2),
                status=WALG_SUCCESS,
                backup_name="base_2026_05_02",
                size_bytes=1024 * 1024 * 100,
                source=WALG_SOURCE_SCHEDULED,
            )
        )
        db_session.commit()

        payload = collect_controls(db_session).to_dict()
        ctrl = _by_id(payload["controls"], "a1_2_base_backups")
        assert ctrl["status"] == STATUS_IMPLEMENTED
        assert ctrl["evidence"]["last_backup_size_bytes"] == 1024 * 1024 * 100

    def test_old_walg_backup_degraded(self, db_session: Session) -> None:
        now = datetime.now(timezone.utc)
        db_session.add(
            WalgBaseBackup(
                started_at=now - timedelta(days=3),
                finished_at=now - timedelta(days=3),
                status=WALG_SUCCESS,
                backup_name="old",
                source=WALG_SOURCE_SCHEDULED,
            )
        )
        db_session.commit()

        payload = collect_controls(db_session).to_dict()
        ctrl = _by_id(payload["controls"], "a1_2_base_backups")
        assert ctrl["status"] == STATUS_DEGRADED

    def test_pitr_drill_recent(self, db_session: Session) -> None:
        now = datetime.now(timezone.utc)
        db_session.add(
            PitrRestoreDrill(
                started_at=now - timedelta(days=10),
                finished_at=now - timedelta(days=10),
                status=PITR_DRILL_SUCCESS,
                user_count=2,
                project_count=3,
                document_count=10,
                source="scheduled",
            )
        )
        db_session.commit()

        payload = collect_controls(db_session).to_dict()
        ctrl = _by_id(payload["controls"], "a1_3_pitr_drill")
        assert ctrl["status"] == STATUS_IMPLEMENTED
        assert ctrl["evidence"]["last_drill_user_count"] == 2

    def test_object_storage_drill_stale(self, db_session: Session) -> None:
        now = datetime.now(timezone.utc)
        db_session.add(
            ObjectStorageRestoreDrill(
                started_at=now - timedelta(days=14),
                finished_at=now - timedelta(days=14),
                status=OBJ_DRILL_SUCCESS,
                sample_size=10,
                success_count=10,
                failure_count=0,
                source="scheduled",
            )
        )
        db_session.commit()

        payload = collect_controls(db_session).to_dict()
        ctrl = _by_id(payload["controls"], "a1_3_object_storage_drill")
        assert ctrl["status"] == STATUS_DEGRADED

    def test_tenant_export_implemented(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Encryption key set + scheduled task on + recent success →
        implemented. Use a real Tenant FK so the row commits."""
        from backend.models.tenants.tenants import Tenant

        tenant = Tenant(slug="t-controls", name="t-controls")
        db_session.add(tenant)
        db_session.commit()
        db_session.refresh(tenant)

        monkeypatch.setattr(settings, "tenant_export_encryption_key", "x" * 32)
        monkeypatch.setattr(settings, "scheduled_tenant_exports_enabled", True)
        now = datetime.now(timezone.utc)
        db_session.add(
            TenantExport(
                tenant_id=tenant.id,
                started_at=now - timedelta(hours=4),
                finished_at=now - timedelta(hours=4),
                status=TENANT_EXPORT_SUCCESS,
                size_bytes=2048,
                encryption_key_fingerprint="abcdef0123456789",
                source="scheduled",
            )
        )
        db_session.commit()

        payload = collect_controls(db_session).to_dict()
        ctrl = _by_id(payload["controls"], "c1_1_tenant_export")
        assert ctrl["status"] == STATUS_IMPLEMENTED
        assert ctrl["evidence"]["last_export_size_bytes"] == 2048

    def test_tenant_export_no_key(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "tenant_export_encryption_key", "")
        payload = collect_controls(db_session).to_dict()
        ctrl = _by_id(payload["controls"], "c1_1_tenant_export")
        assert ctrl["status"] == STATUS_NOT_IMPLEMENTED

    def test_dr_alerts_disabled(self, db_session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings, "scheduled_dr_alerts_enabled", False)
        payload = collect_controls(db_session).to_dict()
        ctrl = _by_id(payload["controls"], "cc7_3_dr_alerts")
        assert ctrl["status"] == STATUS_NOT_IMPLEMENTED

    def test_summary_counts_by_status(self, db_session: Session) -> None:
        payload = collect_controls(db_session).to_dict()
        counts = payload["summary"]
        # Total = sum of histogram = number of controls returned.
        assert sum(counts.values()) == len(payload["controls"])
        # Manual attestation always has ≥2 controls (TLS, change mgmt).
        assert counts[STATUS_MANUAL_ATTESTATION] >= 2


class TestEndpoint:
    def test_unauthenticated_rejected(self, client: TestClient) -> None:
        res = client.get("/api/admin/compliance/controls")
        assert res.status_code in (401, 403)

    def test_non_admin_rejected(self, user_client: TestClient) -> None:
        res = user_client.get("/api/admin/compliance/controls")
        assert res.status_code == 403

    def test_admin_get_returns_rollup(self, admin_client: TestClient) -> None:
        res = admin_client.get("/api/admin/compliance/controls")
        assert res.status_code == 200, res.text
        body = res.json()
        assert "collected_at" in body
        assert isinstance(body["controls"], list)
        assert len(body["controls"]) >= 10
        # Shape contract: each item has the documented keys.
        first = body["controls"][0]
        for k in (
            "id",
            "criterion",
            "category",
            "title",
            "status",
            "summary",
            "evidence",
            "last_evidence_at",
        ):
            assert k in first
        # Summary counts sum to len(controls).
        assert sum(body["summary"].values()) == len(body["controls"])

    def test_admin_get_emits_audit_event(
        self, admin_client: TestClient, db_session: Session
    ) -> None:
        from sqlmodel import select

        from backend.models.audit.logs import AuditLog

        before = int(
            db_session.execute(
                select(__import__("sqlalchemy").func.count())
                .select_from(AuditLog)
                .where(AuditLog.event_type == "admin.soc2.controls")
            ).scalar()
            or 0
        )
        res = admin_client.get("/api/admin/compliance/controls")
        assert res.status_code == 200
        db_session.expire_all()
        after = int(
            db_session.execute(
                select(__import__("sqlalchemy").func.count())
                .select_from(AuditLog)
                .where(AuditLog.event_type == "admin.soc2.controls")
            ).scalar()
            or 0
        )
        assert after == before + 1
