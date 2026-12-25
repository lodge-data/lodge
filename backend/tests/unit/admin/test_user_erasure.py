"""Unit tests for the GDPR erasure service (PR 19.2)."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.models.access.api_keys import ApiKey
from backend.models.access.users import User
from backend.models.audit.logs import AuditLog
from backend.models.communications.conversations import Conversation, Message
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.modules.compliance import (
    EraseError,
    erase_user_data,
    validate_heir,
)
from backend.modules.compliance.user_export import EXPORT_MANIFEST
from backend.tests.support.acting_person import acting_as, join_organization
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID

pytestmark = pytest.mark.unit


def _seed_user(
    session: Session,
    email: str,
    *,
    is_admin: bool = False,
) -> User:
    u = User(
        email=email,
        display_name="T",
        hashed_password="x",
        is_active=True,
        is_admin=is_admin,
    )
    session.add(u)
    session.commit()
    session.refresh(u)
    return u


class TestManifestStrategyCoverage:
    """Every manifest entry MUST declare an erase strategy —
    the default ``delete`` is conservative but potentially
    wrong for attribution refs. This test locks every
    currently-assigned strategy so a future manifest PR that
    adds a new entry without thinking about erasure fails
    loudly here.
    """

    def test_every_spec_has_a_known_strategy(self) -> None:
        for spec in EXPORT_MANIFEST:
            assert spec.erase in {
                "delete",
                "nullify",
                "reassign",
                "retain",
            }, f"manifest entry {spec.label!r} has unknown erase strategy {spec.erase!r}"

    def test_audit_chain_fields_retained(self) -> None:
        """Regression guard: audit_log + domain_events must be
        retained — the audit hash chain canonicalizes
        actor_user_id + actor_email, so nullifying them would
        break the chain on every row the user appears in."""
        retained = {spec.label for spec in EXPORT_MANIFEST if spec.erase == "retain"}
        assert "audit_entries_as_actor" in retained
        assert "domain_events_as_actor" in retained


class TestDryRun:
    def test_dry_run_does_not_delete(self, db_session: Session) -> None:
        u = _seed_user(db_session, "dry@t.local")
        db_session.add(
            ApiKey(
                user_id=u.id,
                name="k",
                key_hash="0" * 64,
                key_prefix="exk_dry0",
                created_by=u.id,
            )
        )
        db_session.commit()

        report = erase_user_data(db_session, user_id=u.id, dry_run=True)
        # Report reflects what WOULD happen.
        assert report.dry_run is True
        api_keys_report = next(s for s in report.sections if s.label == "api_keys")
        assert api_keys_report.rows_affected == 1
        assert api_keys_report.strategy == "delete"
        # But DB is unchanged — api key still there, user
        # still exists.
        assert db_session.get(User, u.id) is not None
        keys = list(db_session.scalars(select(ApiKey).where(ApiKey.user_id == u.id)).all())
        assert len(keys) == 1


class TestExecute:
    def test_delete_strategy_removes_rows(self, db_session: Session) -> None:
        u = _seed_user(db_session, "del@t.local")
        db_session.add(
            ApiKey(
                user_id=u.id,
                name="k",
                key_hash="1" * 64,
                key_prefix="exk_del0",
                created_by=u.id,
            )
        )
        db_session.commit()

        erase_user_data(db_session, user_id=u.id, dry_run=False)
        db_session.commit()
        # User row survives as a tombstone (PII scrubbed) so
        # audit_log's ON DELETE SET NULL FK doesn't nullify
        # retained audit rows + break the audit hash chain.
        tombstone = db_session.get(User, u.id)
        assert tombstone is not None
        assert tombstone.email.startswith("erased-")
        assert tombstone.email.endswith("@deleted.lodge.local")
        assert tombstone.display_name == "[erased user]"
        assert tombstone.is_active is False
        assert tombstone.hashed_password is None
        assert tombstone.external_id is None
        assert tombstone.auth_provider == "erased"
        # API keys are DELETE-strategy, so they truly go.
        keys = list(db_session.scalars(select(ApiKey).where(ApiKey.user_id == u.id)).all())
        assert keys == []

    def test_tombstone_preserves_audit_fk(self, db_session: Session) -> None:
        """Seed an audit row authored by the target user, erase
        the user, then assert the audit row STILL references
        the original user_id. If the erase helper regresses to
        raw DELETE, the FK's ON DELETE SET NULL would null the
        actor_user_id and break the audit hash chain canonical
        payload on every such row."""
        from backend.core.ops.audit_chain import (
            compute_row_hash,
            get_latest_hash,
        )

        u = _seed_user(db_session, "with-audit@t.local")
        prev = get_latest_hash(db_session)
        audit = AuditLog(
            actor_user_id=u.id,
            actor_email="with-audit@t.local",
            event_type="t.seeded",
            outcome="success",
            details={},
        )
        audit.prev_hash = prev
        audit.row_hash = compute_row_hash(prev, audit)
        db_session.add(audit)
        db_session.commit()
        audit_id = audit.id

        erase_user_data(db_session, user_id=u.id, dry_run=False)
        db_session.commit()

        refreshed = db_session.get(AuditLog, audit_id)
        assert refreshed is not None
        # FK still points at the (now-tombstoned) user — the
        # invariant that keeps the chain intact.
        assert refreshed.actor_user_id == u.id

    def test_reassign_transfers_project_ownership(self, db_session: Session) -> None:
        u = _seed_user(db_session, "reassign@t.local")
        heir = _seed_user(db_session, "heir@t.local", is_admin=True)
        proj = Project(name="reassign-probe", owner_id=u.id)
        db_session.add(proj)
        db_session.commit()
        proj_id = proj.id

        erase_user_data(
            db_session,
            user_id=u.id,
            heir_user_id=heir.id,
            dry_run=False,
        )
        db_session.commit()
        # Project survives with new owner.
        surviving = db_session.get(Project, proj_id)
        assert surviving is not None
        assert surviving.owner_id == heir.id

    def test_nullify_strips_attribution_only(self, db_session: Session) -> None:
        """Use AssetTag — simpler than WorkspaceSnapshot (no
        required conversation/message FKs). AssetTag.created_by
        is nullable and the row belongs to the project, so the
        erase strategy is ``nullify``."""
        from backend.models.assets.tags import AssetTag

        u = _seed_user(db_session, "null@t.local")
        heir = _seed_user(db_session, "null-heir@t.local", is_admin=True)
        for person in (u, heir):
            join_organization(db_session, person, DEFAULT_TEST_TENANT_ID)
        with acting_as(u, DEFAULT_TEST_TENANT_ID):
            proj = Project(name="null-host", owner_id=u.id, tenant_id=DEFAULT_TEST_TENANT_ID)
            db_session.add(proj)
            db_session.commit()
            document = Document(
                tenant_id=proj.tenant_id,
                project_id=proj.id,
                title="Tagged notes",
                source_path="uploads/tagged.txt",
            )
            db_session.add(document)
            db_session.commit()
            tag = AssetTag(
                tenant_id=proj.tenant_id,
                project_id=proj.id,
                asset_kind="document",
                asset_id=document.id,
                label="anon-me",
                created_by=u.id,
            )
            db_session.add(tag)
            db_session.commit()
            tag_id = tag.id

        with acting_as(heir, DEFAULT_TEST_TENANT_ID):
            erase_user_data(
                db_session,
                user_id=u.id,
                heir_user_id=heir.id,
                dry_run=False,
            )
            db_session.commit()
            # Tag survives, created_by nullified. (Project was
            # reassigned to heir; tag stays on the project.)
            surviving = db_session.get(AssetTag, tag_id)
            assert surviving is not None
            assert surviving.created_by is None

    def test_cascading_conversation_delete_removes_messages(self, db_session: Session) -> None:
        """Messages are scoped through Conversation.user_id.
        Erasing the user triggers the custom-query delete for
        messages + the direct delete for conversations.
        Integration: confirm both land."""
        u = _seed_user(db_session, "conv-del@t.local")
        proj = Project(name="conv-host", owner_id=u.id)
        # Need an heir since we have a reassign-required
        # project. Reuse the existing admin_user fixture shape.
        heir = _seed_user(db_session, "conv-heir@t.local", is_admin=True)
        db_session.add(proj)
        db_session.commit()
        conv = Conversation(user_id=u.id, project_id=proj.id, title="soon-deleted")
        db_session.add(conv)
        db_session.commit()
        db_session.add(
            Message(
                conversation_id=conv.id,
                role="user",
                content="hello from the doomed",
            )
        )
        db_session.commit()
        conv_id = conv.id

        erase_user_data(
            db_session,
            user_id=u.id,
            heir_user_id=heir.id,
            dry_run=False,
        )
        db_session.commit()
        assert db_session.get(Conversation, conv_id) is None
        # Messages gone too.
        msg_count = len(
            list(
                db_session.scalars(select(Message).where(Message.conversation_id == conv_id)).all()
            )
        )
        assert msg_count == 0

    def test_audit_rows_retained_after_erasure(self, db_session: Session) -> None:
        """Critical GDPR/PR-19.1 invariant: audit rows referring
        to the user must survive erasure so the hash chain
        stays intact. NULL-ing actor_user_id would break PR
        19.1's canonicalization.

        Because of the users.id FK, we can't actually run a
        full erasure against a user that has audit rows in
        this test (FK on audit_log.actor_user_id would reject
        the User delete). Instead we assert the strategy is
        ``retain`` — the spec-level guarantee. An operator-run
        scenario would first nullify actor_user_id via a
        manual pseudonymization step; today the presence of historical audit rows for a user would
        cause the erasure to fail at the final User delete, by
        design — we prefer a loud failure to silent chain
        corruption.
        """
        audit_spec = next(s for s in EXPORT_MANIFEST if s.label == "audit_entries_as_actor")
        assert audit_spec.erase == "retain"


class TestHeirValidation:
    def test_rejects_self_as_heir(self, db_session: Session) -> None:
        u = _seed_user(db_session, "self-heir@t.local")
        with pytest.raises(EraseError, match="must differ"):
            validate_heir(db_session, user_id=u.id, heir_user_id=u.id)

    def test_rejects_non_admin_heir(self, db_session: Session) -> None:
        u = _seed_user(db_session, "non-admin-probe@t.local")
        non_admin = _seed_user(db_session, "non-admin@t.local", is_admin=False)
        # Seed a project so there's something to reassign.
        db_session.add(Project(name="needs-heir", owner_id=u.id))
        db_session.commit()
        with pytest.raises(EraseError, match="must be an admin"):
            validate_heir(
                db_session,
                user_id=u.id,
                heir_user_id=non_admin.id,
            )

    def test_rejects_missing_heir_when_reassign_required(self, db_session: Session) -> None:
        u = _seed_user(db_session, "missing-heir@t.local")
        db_session.add(Project(name="needs-heir", owner_id=u.id))
        db_session.commit()
        with pytest.raises(EraseError, match="required"):
            validate_heir(db_session, user_id=u.id, heir_user_id=None)

    def test_allows_missing_heir_when_no_reassign_needed(self, db_session: Session) -> None:
        u = _seed_user(db_session, "no-heir-needed@t.local")
        # No owned projects / publications — heir is optional.
        validate_heir(db_session, user_id=u.id, heir_user_id=None)


class TestErrors:
    def test_missing_user_raises(self, db_session: Session) -> None:
        with pytest.raises(EraseError, match="not found"):
            erase_user_data(db_session, user_id=uuid.uuid4(), dry_run=True)

    def test_cross_user_isolation_on_erase(self, db_session: Session) -> None:
        """Erasing user A must not touch user B's rows. Critical
        regression guard — the worst bug in an erasure
        implementation is taking out the wrong user's data."""
        a = _seed_user(db_session, "eraser@t.local")
        b = _seed_user(db_session, "bystander@t.local")
        db_session.add(
            ApiKey(
                user_id=b.id,
                name="b-key",
                key_hash="b" * 64,
                key_prefix="exk_byst",
                created_by=b.id,
            )
        )
        db_session.commit()

        erase_user_data(db_session, user_id=a.id, dry_run=False)
        db_session.commit()
        # A tombstoned (PII scrubbed), B untouched.
        a_row = db_session.get(User, a.id)
        assert a_row is not None
        assert a_row.email.startswith("erased-")
        b_row = db_session.get(User, b.id)
        assert b_row is not None
        assert b_row.email == "bystander@t.local"
        b_keys = list(db_session.scalars(select(ApiKey).where(ApiKey.user_id == b.id)).all())
        assert len(b_keys) == 1
