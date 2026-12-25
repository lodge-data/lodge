"""Unit tests for per-kind retention policies."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session

from backend.models.documents.documents import Document
from backend.modules.assets.types import AssetKind
from backend.modules.retention import (
    PolicyAlreadyExistsError,
    PolicyNotFoundError,
    apply_policy,
    create_policy,
    delete_policy,
    get_policy,
    list_policies,
    update_policy,
)

pytestmark = pytest.mark.unit


class TestCRUD:
    def test_create_populates_fields(self, db_session: Session) -> None:
        actor = uuid.uuid4()
        p = create_policy(
            db_session,
            asset_kind="document",
            archive_after_days=30,
            created_by=actor,
            description="archive stale docs",
        )
        assert p.asset_kind == "document"
        assert p.archive_after_days == 30
        assert p.enabled is True
        assert p.created_by == actor

    def test_duplicate_kind_rejected(self, db_session: Session) -> None:
        actor = uuid.uuid4()
        create_policy(
            db_session,
            asset_kind="document",
            archive_after_days=30,
            created_by=actor,
        )
        db_session.commit()
        with pytest.raises(PolicyAlreadyExistsError):
            create_policy(
                db_session,
                asset_kind="document",
                archive_after_days=60,
                created_by=actor,
            )

    def test_list_sorts_by_kind(self, db_session: Session) -> None:
        actor = uuid.uuid4()
        create_policy(db_session, asset_kind="entity", archive_after_days=30, created_by=actor)
        create_policy(db_session, asset_kind="document", archive_after_days=60, created_by=actor)
        db_session.commit()
        rows = list_policies(db_session)
        kinds = [r.asset_kind for r in rows]
        assert kinds == sorted(kinds)

    def test_update_changes_only_set_fields(self, db_session: Session) -> None:
        p = create_policy(
            db_session,
            asset_kind="document",
            archive_after_days=30,
            created_by=uuid.uuid4(),
        )
        db_session.commit()
        updated = update_policy(
            db_session,
            policy_id=p.id,
            archive_after_days=90,
        )
        assert updated.archive_after_days == 90
        assert updated.enabled is True  # untouched

    def test_update_rejects_invalid_days(self, db_session: Session) -> None:
        p = create_policy(
            db_session,
            asset_kind="document",
            archive_after_days=30,
            created_by=uuid.uuid4(),
        )
        db_session.commit()
        with pytest.raises(ValueError, match=">= 1"):
            update_policy(db_session, policy_id=p.id, archive_after_days=0)

    def test_delete(self, db_session: Session) -> None:
        p = create_policy(
            db_session,
            asset_kind="document",
            archive_after_days=30,
            created_by=uuid.uuid4(),
        )
        db_session.commit()
        delete_policy(db_session, policy_id=p.id)
        db_session.commit()
        assert get_policy(db_session, policy_id=p.id) is None

    def test_delete_missing_raises(self, db_session: Session) -> None:
        with pytest.raises(PolicyNotFoundError):
            delete_policy(db_session, policy_id=uuid.uuid4())

    def test_unknown_kind_rejected(self, db_session: Session) -> None:
        with pytest.raises(ValueError):
            create_policy(
                db_session,
                asset_kind="not-a-real-kind",
                archive_after_days=30,
                created_by=uuid.uuid4(),
            )


class TestApplyPolicy:
    def _seed_doc(self, db: Session, *, updated_at: datetime, archived: bool = False) -> Document:
        doc = Document(
            title=f"doc-{updated_at.isoformat()}",
            source_path=f"src-{uuid.uuid4()}",
            mime_type="text/plain",
            processing_status="complete",
        )
        doc.updated_at = updated_at
        if archived:
            doc.archived_at = updated_at + timedelta(hours=1)
        db.add(doc)
        db.commit()
        db.refresh(doc)
        # Re-pin updated_at because the onupdate hook may have
        # bumped it on commit.
        doc.updated_at = updated_at
        db.add(doc)
        db.commit()
        db.refresh(doc)
        return doc

    def test_archives_rows_older_than_cutoff(self, db_session: Session) -> None:
        now = datetime(2026, 4, 20, 12, 0, tzinfo=timezone.utc)
        policy = create_policy(
            db_session,
            asset_kind="document",
            archive_after_days=30,
            created_by=uuid.uuid4(),
        )
        db_session.commit()

        old = self._seed_doc(db_session, updated_at=now - timedelta(days=45))
        fresh = self._seed_doc(db_session, updated_at=now - timedelta(days=10))

        result = apply_policy(db_session, policy, now=now)
        db_session.commit()
        assert result.archived_count == 1
        assert result.capped is False

        db_session.refresh(old)
        db_session.refresh(fresh)
        assert old.archived_at is not None
        assert fresh.archived_at is None

    def test_skips_already_archived(self, db_session: Session) -> None:
        now = datetime(2026, 4, 20, 12, 0, tzinfo=timezone.utc)
        policy = create_policy(
            db_session,
            asset_kind="document",
            archive_after_days=30,
            created_by=uuid.uuid4(),
        )
        db_session.commit()
        self._seed_doc(db_session, updated_at=now - timedelta(days=90), archived=True)
        result = apply_policy(db_session, policy, now=now)
        assert result.archived_count == 0

    def test_disabled_policy_is_noop(self, db_session: Session) -> None:
        now = datetime.now(timezone.utc)
        policy = create_policy(
            db_session,
            asset_kind="document",
            archive_after_days=1,
            created_by=uuid.uuid4(),
            enabled=False,
        )
        db_session.commit()
        old = self._seed_doc(db_session, updated_at=now - timedelta(days=30))
        result = apply_policy(db_session, policy, now=now)
        db_session.commit()
        assert result.archived_count == 0
        db_session.refresh(old)
        assert old.archived_at is None

    def test_cap_hit_surfaces_truncation(self, db_session: Session) -> None:
        now = datetime(2026, 4, 20, 12, 0, tzinfo=timezone.utc)
        policy = create_policy(
            db_session,
            asset_kind="document",
            archive_after_days=30,
            created_by=uuid.uuid4(),
        )
        db_session.commit()
        # Seed 5 old docs; cap at 3.
        for i in range(5):
            self._seed_doc(
                db_session,
                updated_at=now - timedelta(days=90 + i),
            )
        result = apply_policy(db_session, policy, now=now, max_archives=3)
        db_session.commit()
        assert result.archived_count == 3
        assert result.capped is True

    def test_updates_last_applied_metadata(self, db_session: Session) -> None:
        now = datetime(2026, 4, 20, 12, 0, tzinfo=timezone.utc)
        policy = create_policy(
            db_session,
            asset_kind="document",
            archive_after_days=30,
            created_by=uuid.uuid4(),
        )
        db_session.commit()
        self._seed_doc(db_session, updated_at=now - timedelta(days=45))
        apply_policy(db_session, policy, now=now)
        db_session.commit()
        db_session.refresh(policy)
        assert policy.last_applied_at is not None
        assert policy.last_archived_count == 1

    def test_null_tenant_policy_scopes_to_null_tenant_rows(self, db_session: Session) -> None:
        """Regression guard for the tenant-scoping footgun: a
        NULL-tenant policy must scope to NULL-tenant rows ONLY, never
        "every row." Otherwise a legacy policy would archive every
        tenant's data the moment tenant_id starts being populated on
        asset rows."""
        now = datetime(2026, 4, 20, 12, 0, tzinfo=timezone.utc)
        policy = create_policy(
            db_session,
            asset_kind="document",
            archive_after_days=30,
            created_by=uuid.uuid4(),
        )
        assert policy.tenant_id is None
        db_session.commit()

        # Seed one NULL-tenant old doc, one tenant-scoped old
        # doc — only the NULL-tenant one should archive.
        null_tenant_doc = self._seed_doc(db_session, updated_at=now - timedelta(days=60))
        tenant_id = uuid.uuid4()
        tenanted_doc = self._seed_doc(db_session, updated_at=now - timedelta(days=60))
        tenanted_doc.tenant_id = tenant_id
        db_session.add(tenanted_doc)
        db_session.commit()

        result = apply_policy(db_session, policy, now=now)
        db_session.commit()
        assert result.archived_count == 1

        db_session.refresh(null_tenant_doc)
        db_session.refresh(tenanted_doc)
        assert null_tenant_doc.archived_at is not None
        assert tenanted_doc.archived_at is None

    def test_policy_rejects_asset_kinds_without_archive_fields(self, db_session: Session) -> None:
        """Unsupported kinds fail at creation rather than silently skipping on apply."""
        from backend.modules.assets.registry import model_for

        for kind in AssetKind:
            model = model_for(kind)
            if hasattr(model, "archived_at") and hasattr(model, "updated_at"):
                continue
            with pytest.raises(ValueError, match="retention is not supported"):
                create_policy(
                    db_session,
                    asset_kind=kind,
                    archive_after_days=30,
                    created_by=uuid.uuid4(),
                )
