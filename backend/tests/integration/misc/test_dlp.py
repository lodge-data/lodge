"""DLP scan hooks across exports and publications.

Covers:
- The pure scanner (`scan_text`, `scan_payload`) detects every
  category in the de-identify regex set, never returns matched
  text, and respects the size cap with a `truncated` flag.
- `apply_dlp_check` emits a `dlp.scan` audit row with the right
  outcome (success when clean, failure when findings) and obeys
  the block-on-findings setting.
- The audit row never carries the matched strings — only counts.
- Disabled mode short-circuits.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.config import settings
from backend.models.audit.logs import AuditLog
from backend.modules.compliance.dlp import (
    SURFACE_TENANT_EXPORT,
    SURFACE_USER_EXPORT,
    DlpBlockedError,
    DlpScanResult,
    apply_dlp_check,
    scan_payload,
    scan_text,
)
from backend.tests.support.audit_chain_tampering import audit_chain_tampering

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------------------
# Pure scanner
# ---------------------------------------------------------------------------


class TestScanText:
    def test_clean_text_returns_empty(self) -> None:
        result = scan_text("Hello world. Lodge is a research platform.")
        assert isinstance(result, DlpScanResult)
        assert result.has_findings is False
        assert result.findings == {}
        assert result.total_count == 0
        assert result.truncated is False

    def test_empty_input(self) -> None:
        assert scan_text("").findings == {}
        assert scan_text(None).findings == {}  # type: ignore[arg-type]

    def test_detects_ssn(self) -> None:
        result = scan_text("Patient SSN: 123-45-6789, repeated 123-45-6789")
        assert result.findings.get("SSN") == 2
        assert result.has_findings

    def test_detects_email(self) -> None:
        result = scan_text("Contact alice@example.com or bob@example.org")
        assert result.findings.get("EMAIL") == 2

    def test_detects_phone(self) -> None:
        result = scan_text("Call (555) 123-4567 or 555-987-6543 or +1-202-555-0100")
        assert result.findings.get("PHONE", 0) >= 3

    def test_detects_ipv4(self) -> None:
        result = scan_text("IPs 192.168.1.1, 10.0.0.5, 8.8.8.8")
        assert result.findings.get("IPV4") == 3

    def test_detects_dates(self) -> None:
        result = scan_text("Visit on 2024-03-15. Follow-up on 4/2/2024.")
        # ISO and US patterns count separately.
        assert (result.findings.get("DATE_ISO", 0) + result.findings.get("DATE_US", 0)) >= 2

    def test_does_not_return_matched_text(self) -> None:
        """Audit-safety invariant: result.to_dict() must not
        contain any of the matched strings."""
        leak = "alice@example.com 123-45-6789"
        result = scan_text(leak)
        as_dict = result.to_dict()
        # Findings dict has counts only.
        for k, v in as_dict["findings"].items():
            assert isinstance(k, str)
            assert isinstance(v, int)
        # Serialized form must NOT contain the leaked tokens.
        import json

        serialized = json.dumps(as_dict)
        assert "alice@example.com" not in serialized
        assert "123-45-6789" not in serialized

    def test_respects_max_bytes_with_truncated_flag(self) -> None:
        leak = "x" * 100 + "alice@example.com" + "y" * 100
        # Cap below the email's offset → email never gets scanned,
        # but truncated flag fires.
        result = scan_text(leak, max_bytes=50)
        assert result.truncated is True
        assert result.scanned_bytes == 50
        assert result.findings == {}


class TestScanPayload:
    def test_nested_dict_findings(self) -> None:
        payload = {
            "users": [
                {"name": "Alice", "email": "alice@example.com"},
                {"name": "Bob", "ssn": "123-45-6789"},
            ],
            "metadata": {"contact": "555-123-4567"},
        }
        result = scan_payload(payload)
        assert result.findings.get("EMAIL", 0) == 1
        assert result.findings.get("SSN", 0) == 1
        assert result.findings.get("PHONE", 0) == 1

    def test_non_serializable_falls_back(self) -> None:
        # uuid is not JSON-serializable by default.
        payload = {"id": uuid.uuid4(), "email": "x@y.com"}
        result = scan_payload(payload)
        assert result.findings.get("EMAIL") == 1


# ---------------------------------------------------------------------------
# apply_dlp_check + audit emission
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _wipe_audit(db_session: Session):
    from sqlalchemy import text

    with audit_chain_tampering(db_session):
        db_session.execute(text("DELETE FROM audit_log"))
        db_session.commit()


def _count_audit_events(db_session: Session, event_type: str) -> int:
    rows = list(db_session.scalars(select(AuditLog).where(AuditLog.event_type == event_type)).all())
    return len(rows)


def _last_audit_event(db_session: Session, event_type: str) -> AuditLog:
    return db_session.scalars(
        select(AuditLog)
        .where(AuditLog.event_type == event_type)
        .order_by(AuditLog.created_at.desc())  # type: ignore[attr-defined]
        .limit(1)
    ).one()


class TestApplyDlpCheck:
    def test_clean_payload_emits_success_audit(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "dlp_scan_enabled", True)
        monkeypatch.setattr(settings, "dlp_block_on_findings", False)
        result = apply_dlp_check(
            {"name": "no PHI here"},
            surface=SURFACE_USER_EXPORT,
            target_id="t1",
            session=db_session,
        )
        db_session.commit()
        assert result.has_findings is False
        assert _count_audit_events(db_session, "dlp.scan") == 1
        row = _last_audit_event(db_session, "dlp.scan")
        assert row.outcome == "success"
        assert row.target_type == SURFACE_USER_EXPORT

    def test_payload_with_findings_warn_mode_passes(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "dlp_scan_enabled", True)
        monkeypatch.setattr(settings, "dlp_block_on_findings", False)
        result = apply_dlp_check(
            {"email": "alice@example.com", "ssn": "123-45-6789"},
            surface=SURFACE_TENANT_EXPORT,
            target_id="t2",
            session=db_session,
        )
        db_session.commit()
        assert result.has_findings
        assert result.total_count == 2
        # No raise. Audit row is failure-outcome but the function returned.
        row = _last_audit_event(db_session, "dlp.scan")
        assert row.outcome == "failure"

    def test_payload_with_findings_block_mode_raises(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "dlp_scan_enabled", True)
        monkeypatch.setattr(settings, "dlp_block_on_findings", True)
        with pytest.raises(DlpBlockedError) as ei:
            apply_dlp_check(
                {"email": "alice@example.com"},
                surface=SURFACE_USER_EXPORT,
                target_id="t3",
                session=db_session,
            )
        # Audit row was emitted BEFORE the raise so operators can
        # see why the block fired.
        db_session.commit()
        assert _count_audit_events(db_session, "dlp.scan") == 1
        assert ei.value.result.findings.get("EMAIL") == 1

    def test_disabled_emits_scan_disabled_audit(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Critical /security audit: an admin who disables DLP
        must still leave a forensic trail. dlp.scan_disabled
        records the bypass even when no scan ran."""
        monkeypatch.setattr(settings, "dlp_scan_enabled", False)
        result = apply_dlp_check(
            {"email": "alice@example.com"},
            surface=SURFACE_USER_EXPORT,
            target_id="t4",
            session=db_session,
        )
        db_session.commit()
        # No findings (scan didn't run).
        assert result.has_findings is False
        # No dlp.scan event — but a dlp.scan_disabled WAS emitted.
        assert _count_audit_events(db_session, "dlp.scan") == 0
        assert _count_audit_events(db_session, "dlp.scan_disabled") == 1

    def test_audit_details_carry_no_matched_text(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Critical privacy invariant: the audit row's details must
        contain only counts, never the matched strings."""
        monkeypatch.setattr(settings, "dlp_scan_enabled", True)
        monkeypatch.setattr(settings, "dlp_block_on_findings", False)
        leak_email = "leakyguy@example.com"
        leak_ssn = "987-65-4321"
        apply_dlp_check(
            {"email": leak_email, "ssn": leak_ssn},
            surface=SURFACE_USER_EXPORT,
            target_id="t5",
            session=db_session,
        )
        db_session.commit()
        row = _last_audit_event(db_session, "dlp.scan")
        import json

        # Pydantic v2 serializes details as dict; cast to JSON to scan.
        details_json = json.dumps(row.details)
        assert leak_email not in details_json
        assert leak_ssn not in details_json
        # But counts are present.
        assert "EMAIL" in details_json
        assert "SSN" in details_json


# ---------------------------------------------------------------------------
# Endpoint-level integration: GDPR user export + tenant export hooks
# ---------------------------------------------------------------------------


class TestUserExportEndpointDlp:
    def test_clean_export_emits_dlp_audit(
        self,
        admin_client,
        db_session: Session,
        normal_user,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(settings, "dlp_scan_enabled", True)
        monkeypatch.setattr(settings, "dlp_block_on_findings", False)
        res = admin_client.get(f"/api/admin/compliance/users/{normal_user.id}/export")
        assert res.status_code == 200, res.text
        # The dlp.scan audit row was emitted alongside the
        # admin.gdpr.export row.
        assert _count_audit_events(db_session, "dlp.scan") == 1

    def test_block_mode_returns_409(
        self,
        admin_client,
        db_session: Session,
        normal_user,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The default user-export bundle for a fresh user is
        clean enough that the regex doesn't trip; force a block
        by stubbing the DLP gate to find a synthetic SSN."""
        monkeypatch.setattr(settings, "dlp_scan_enabled", True)
        monkeypatch.setattr(settings, "dlp_block_on_findings", True)
        import backend.modules.compliance.dlp as dlp_mod

        original_scan = dlp_mod.scan_payload

        def _force_findings(payload: object, *, max_bytes: int = 10 * 1024 * 1024) -> DlpScanResult:
            return DlpScanResult(
                findings={"SSN": 1},
                scanned_bytes=64,
                truncated=False,
            )

        monkeypatch.setattr(dlp_mod, "scan_payload", _force_findings)
        res = admin_client.get(f"/api/admin/compliance/users/{normal_user.id}/export")
        assert res.status_code == 409, res.text
        assert "DLP block" in res.text
        # Even on block, the dlp.scan audit row should be present.
        assert _count_audit_events(db_session, "dlp.scan") == 1
        # And the admin.gdpr.export row should NOT be present —
        # the block fired before it was emitted.
        assert _count_audit_events(db_session, "admin.gdpr.export") == 0
        monkeypatch.setattr(dlp_mod, "scan_payload", original_scan)

    def test_disabled_emits_scan_disabled_audit(
        self,
        admin_client,
        db_session: Session,
        normal_user,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(settings, "dlp_scan_enabled", False)
        res = admin_client.get(f"/api/admin/compliance/users/{normal_user.id}/export")
        assert res.status_code == 200, res.text
        # /security: disabling DLP must NOT produce an
        # untraceable export. dlp.scan is absent (no scan ran)
        # but dlp.scan_disabled records the bypass.
        assert _count_audit_events(db_session, "dlp.scan") == 0
        assert _count_audit_events(db_session, "dlp.scan_disabled") == 1


class TestTenantExportEndpointDlp:
    def test_clean_tenant_export_emits_dlp_audit(
        self,
        admin_client,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from backend.models.tenants.tenants import Tenant

        monkeypatch.setattr(settings, "dlp_scan_enabled", True)
        monkeypatch.setattr(settings, "dlp_block_on_findings", False)

        tenant = Tenant(
            id=uuid.uuid4(),
            slug="t-dlp",
            name="DLP test tenant",
        )
        db_session.add(tenant)
        db_session.commit()

        res = admin_client.get(f"/api/admin/compliance/tenants/{tenant.id}/export")
        assert res.status_code == 200, res.text
        assert _count_audit_events(db_session, "dlp.scan") == 1

    def test_tenant_export_block_mode_409(
        self,
        admin_client,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from backend.models.tenants.tenants import Tenant

        monkeypatch.setattr(settings, "dlp_scan_enabled", True)
        monkeypatch.setattr(settings, "dlp_block_on_findings", True)
        import backend.modules.compliance.dlp as dlp_mod

        def _force_findings(payload: object, *, max_bytes: int = 10 * 1024 * 1024) -> DlpScanResult:
            return DlpScanResult(
                findings={"EMAIL": 5, "PHONE": 2},
                scanned_bytes=100,
                truncated=False,
            )

        monkeypatch.setattr(dlp_mod, "scan_payload", _force_findings)
        tenant = Tenant(
            id=uuid.uuid4(),
            slug="t-dlp-block",
            name="Block test",
        )
        db_session.add(tenant)
        db_session.commit()

        res = admin_client.get(f"/api/admin/compliance/tenants/{tenant.id}/export")
        assert res.status_code == 409
        assert "7 sensitive pattern" in res.text


# ---------------------------------------------------------------------------
# Endpoint-level integration: publication-at-publish hook
# ---------------------------------------------------------------------------


class TestPublicationDlpHook:
    def test_block_mode_rolls_back_publication(
        self,
        admin_client,
        db_session: Session,
        project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Block mode must NOT persist the PublishedDataset row.
        Audit-of-block must still fire so operators see the cause."""
        monkeypatch.setattr(settings, "dlp_scan_enabled", True)
        monkeypatch.setattr(settings, "dlp_block_on_findings", True)
        import backend.modules.compliance.dlp as dlp_mod

        def _force_findings(payload: object, *, max_bytes: int = 10 * 1024 * 1024) -> DlpScanResult:
            return DlpScanResult(
                findings={"SSN": 1},
                scanned_bytes=200,
                truncated=False,
            )

        monkeypatch.setattr(dlp_mod, "scan_payload", _force_findings)

        from backend.models.documents.workspaces import DocumentWorkspace

        workspace = DocumentWorkspace(
            id=uuid.uuid4(),
            project_id=project.id,
            name="DLP block test workspace",
            content_format="plain_text",
            materialized_text="DLP test content",
        )
        db_session.add(workspace)
        db_session.commit()

        res = admin_client.post(
            f"/api/projects/{project.id}/publications",
            json={
                "source_type": "document_workspace",
                "source_id": str(workspace.id),
                "label": "DLP block target",
                "visibility": "org",
            },
        )
        assert res.status_code == 409, res.text
        # Audit-of-block fired.
        assert _count_audit_events(db_session, "dlp.scan") >= 1
        # Publication row was NOT persisted.
        from backend.models.publishing import PublishedDataset

        rows = list(
            db_session.scalars(
                select(PublishedDataset).where(PublishedDataset.project_id == project.id)
            ).all()
        )
        assert len(rows) == 0
