"""Unit tests for ``build_tenant_export``."""

from __future__ import annotations

import uuid
from unittest.mock import MagicMock

import pytest

from backend.models.projects.projects import Project
from backend.modules.compliance.tenant_export import (
    TENANT_EXPORT_MANIFEST,
    ExportSpec,
    TenantExportBundle,
    build_tenant_export,
)


class TestBuildTenantExport:
    def test_returns_bundle_with_all_manifest_sections(self) -> None:
        session = MagicMock()
        session.scalars.return_value.all.return_value = []

        tenant_id = uuid.uuid4()
        bundle = build_tenant_export(session, tenant_id=tenant_id)

        assert isinstance(bundle, TenantExportBundle)
        assert bundle.tenant_id == tenant_id
        assert len(bundle.sections) == len(TENANT_EXPORT_MANIFEST)
        assert bundle.manifest_version == 1
        assert bundle.truncated_any is False

    def test_none_tenant_id_produces_valid_bundle(self) -> None:
        session = MagicMock()
        session.scalars.return_value.all.return_value = []

        bundle = build_tenant_export(session, tenant_id=None)

        assert bundle.tenant_id is None
        assert len(bundle.sections) > 0

    def test_custom_manifest_slices_sections(self) -> None:
        session = MagicMock()
        session.scalars.return_value.all.return_value = []

        narrow = (ExportSpec(model=Project, column="tenant_id", label="projects"),)
        bundle = build_tenant_export(session, tenant_id=uuid.uuid4(), manifest=narrow)

        assert list(bundle.sections.keys()) == ["projects"]

    def test_duplicate_label_raises_value_error(self) -> None:
        session = MagicMock()
        session.scalars.return_value.all.return_value = []

        bad_manifest = (
            ExportSpec(model=Project, column="tenant_id", label="projects"),
            ExportSpec(model=Project, column="tenant_id", label="projects"),
        )
        with pytest.raises(ValueError, match="duplicate"):
            build_tenant_export(session, tenant_id=uuid.uuid4(), manifest=bad_manifest)

    def test_truncation_flag_set_when_cap_hit(self) -> None:
        session = MagicMock()
        # Return more rows than max_rows_per_table + 1 to trigger truncation.
        fake_rows = [MagicMock(spec=Project) for _ in range(6)]
        for r in fake_rows:
            r.model_dump.return_value = {"id": str(uuid.uuid4())}
        session.scalars.return_value.all.return_value = fake_rows

        narrow = (ExportSpec(model=Project, column="tenant_id", label="projects"),)
        bundle = build_tenant_export(
            session,
            tenant_id=uuid.uuid4(),
            manifest=narrow,
            max_rows_per_table=5,
        )

        assert bundle.truncated_any is True
        assert bundle.sections["projects"]["truncated"] is True
        assert bundle.sections["projects"]["count"] == 5

    def test_exported_at_is_iso_utc_string(self) -> None:
        session = MagicMock()
        session.scalars.return_value.all.return_value = []

        bundle = build_tenant_export(
            session,
            tenant_id=uuid.uuid4(),
            manifest=(ExportSpec(model=Project, column="tenant_id", label="projects"),),
        )

        assert "T" in bundle.exported_at
        assert bundle.exported_at.endswith("+00:00") or bundle.exported_at.endswith("Z")

    def test_secrets_excluded_from_webhook_section(self) -> None:
        """WebhookSubscription.secret must never appear in bundle rows."""
        webhook_spec = next(s for s in TENANT_EXPORT_MANIFEST if s.label == "webhook_subscriptions")
        assert "secret" in webhook_spec.exclude

    def test_alert_channel_credentials_excluded(self) -> None:
        channel_spec = next(s for s in TENANT_EXPORT_MANIFEST if s.label == "alert_channels")
        assert "auth_token_encrypted" in channel_spec.exclude

    def test_api_key_hash_excluded(self) -> None:
        api_key_spec = next(s for s in TENANT_EXPORT_MANIFEST if s.label == "api_keys")
        assert "key_hash" in api_key_spec.exclude

    def test_tenant_secret_ciphertext_excluded(self) -> None:
        secret_spec = next(s for s in TENANT_EXPORT_MANIFEST if s.label == "tenant_secrets")
        assert "ciphertext" in secret_spec.exclude
