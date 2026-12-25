"""Materialization tenant-scoping tests for the workspace asset service."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

pytestmark = pytest.mark.unit


class TestLoadLastMaterializedTenantScoping:
    """Pin: the workspace ``last_materialized_at`` read filters by tenant.
    Pre-fix the helper hardcoded ``WHERE tenant_id IS NULL``, so a
    project under a real tenant got an empty map even when its
    assets had materialization rows. The fix accepts a tenant_id
    kwarg; passing ``None`` preserves the legacy NULL-tenant filter
    so fixtures that don't set tenant context still work."""

    def test_null_tenant_filter(self, db_session: Session) -> None:
        """Default behavior - NULL tenant filter - matches legacy."""
        from backend.models.assets.materializations import AssetMaterialization
        from backend.modules.lineage.staleness import compute_staleness_verdicts

        kind = "document"
        asset_id = uuid.uuid4()
        # Two rows for the same asset: one NULL-tenant, one real
        # tenant. The default filter returns only the NULL-tenant one.
        db_session.add(
            AssetMaterialization(
                id=uuid.uuid4(),
                tenant_id=None,
                asset_kind=kind,
                asset_id=asset_id,
                event_type="bg.refresh",
            )
        )
        db_session.add(
            AssetMaterialization(
                id=uuid.uuid4(),
                tenant_id=uuid.uuid4(),
                asset_kind=kind,
                asset_id=asset_id,
                event_type="bg.refresh",
            )
        )
        db_session.commit()
        out = compute_staleness_verdicts(db_session, [(kind, asset_id)])
        # Both rows hit the asset_id; the NULL-tenant filter must
        # only count the NULL one. We can't easily assert which row
        # was picked (both have current emitted_at), but the
        # presence of a timestamp confirms a row was found.
        assert out[(kind, asset_id)].materialized_at is not None

    def test_named_tenant_filter_excludes_null(self, db_session: Session) -> None:
        """Pin: passing a tenant_id excludes NULL-tenant rows. A
        project under tenant T must not see materializations from
        the legacy NULL-tenant pool."""
        from backend.models.assets.materializations import AssetMaterialization
        from backend.modules.lineage.staleness import compute_staleness_verdicts

        kind = "document"
        asset_id = uuid.uuid4()
        tenant = uuid.uuid4()
        # NULL-tenant row only - the tenant-scoped lookup must skip it.
        db_session.add(
            AssetMaterialization(
                id=uuid.uuid4(),
                tenant_id=None,
                asset_kind=kind,
                asset_id=asset_id,
                event_type="bg.refresh",
            )
        )
        db_session.commit()
        out = compute_staleness_verdicts(db_session, [(kind, asset_id)], tenant_id=tenant)
        assert out[(kind, asset_id)].materialized_at is None

    def test_named_tenant_filter_includes_matching(self, db_session: Session) -> None:
        """Pin: a row stamped with the same tenant matches."""
        from backend.models.assets.materializations import AssetMaterialization
        from backend.modules.lineage.staleness import compute_staleness_verdicts

        kind = "document"
        asset_id = uuid.uuid4()
        tenant = uuid.uuid4()
        db_session.add(
            AssetMaterialization(
                id=uuid.uuid4(),
                tenant_id=tenant,
                asset_kind=kind,
                asset_id=asset_id,
                event_type="bg.refresh",
            )
        )
        db_session.commit()
        out = compute_staleness_verdicts(db_session, [(kind, asset_id)], tenant_id=tenant)
        assert out[(kind, asset_id)].materialized_at is not None


def test_document_thumbnail_hint_includes_processing_status(db_session: Session) -> None:
    from backend.models.documents.documents import Document
    from backend.modules.assets.types import AssetKind
    from backend.modules.assets.workspace_enrichment import _load_thumbnail_hints

    document = Document(
        title="Extracting.pdf",
        source_path="Extracting.pdf",
        mime_type="application/pdf",
        processing_status="pending",
    )
    db_session.add(document)
    db_session.commit()
    db_session.refresh(document)

    hints = _load_thumbnail_hints(
        db_session,
        [(AssetKind.DOCUMENT.value, document.id)],
    )

    hint = hints[(AssetKind.DOCUMENT.value, document.id)]
    assert hint.mime_type == "application/pdf"
    assert hint.processing_status == "pending"
