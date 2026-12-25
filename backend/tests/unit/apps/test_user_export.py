"""Unit tests for the GDPR portability export service (PR 19.3)."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.access.api_keys import ApiKey
from backend.models.access.users import User
from backend.models.communications.conversations import Conversation
from backend.models.projects.projects import Project
from backend.modules.compliance import build_user_export
from backend.modules.compliance.user_export import EXPORT_MANIFEST, ExportSpec

pytestmark = pytest.mark.unit


def _seed_user(session: Session, email: str = "gdpr@test.local") -> User:
    u = User(
        email=email,
        display_name="Gdpr Tester",
        hashed_password="x",
        is_active=True,
    )
    session.add(u)
    session.commit()
    session.refresh(u)
    return u


class TestManifestInvariants:
    def test_labels_unique(self) -> None:
        """Duplicate labels would silently overwrite sections.
        The service raises on the duplicate — this test locks
        the manifest as-shipped."""
        labels = [spec.label for spec in EXPORT_MANIFEST]
        dupes = [label for label in labels if labels.count(label) > 1]
        assert len(labels) == len(set(labels)), f"duplicate export labels: {dupes}"

    def test_columns_exist(self) -> None:
        """Every manifest entry's ``column`` attr must exist on
        the referenced model. Guard against typos that would
        crash the whole export the first time a user with that
        row type ran it. Custom-query specs skip this check —
        they don't use the declared column."""
        for spec in EXPORT_MANIFEST:
            if spec.custom_query is not None:
                continue
            assert hasattr(spec.model, spec.column), (
                f"{spec.model.__name__} has no attribute "
                f"{spec.column!r} (manifest label {spec.label!r})"
            )


class TestBuildUserExport:
    def test_includes_own_user_row(self, db_session: Session) -> None:
        u = _seed_user(db_session, "self@t.local")
        bundle = build_user_export(db_session, user_id=u.id)
        assert "user" in bundle.sections
        assert bundle.sections["user"]["count"] == 1
        assert bundle.sections["user"]["rows"][0]["email"] == "self@t.local"

    def test_gathers_owned_project(self, db_session: Session) -> None:
        u = _seed_user(db_session, "proj@t.local")
        proj = Project(name="mine", owner_id=u.id)
        db_session.add(proj)
        db_session.commit()
        bundle = build_user_export(db_session, user_id=u.id)
        owned = bundle.sections["owned_projects"]
        assert owned["count"] == 1
        assert owned["rows"][0]["name"] == "mine"

    def test_excludes_other_users_rows(self, db_session: Session) -> None:
        """Another user's project must NOT appear in this
        user's bundle. Regression for a future manifest entry
        accidentally dropping its filter."""
        me = _seed_user(db_session, "me@t.local")
        them = _seed_user(db_session, "them@t.local")
        db_session.add(Project(name="not-mine", owner_id=them.id))
        db_session.commit()
        bundle = build_user_export(db_session, user_id=me.id)
        assert bundle.sections["owned_projects"]["count"] == 0
        # Own-user section still only has my row.
        assert bundle.sections["user"]["count"] == 1
        assert bundle.sections["user"]["rows"][0]["email"] == "me@t.local"

    def test_unknown_user_returns_empty_bundle(self, db_session: Session) -> None:
        """Building a bundle for a user that doesn't exist
        returns every section with 0 rows — callers (the admin
        endpoint) are responsible for 404ing ahead of this
        call. Still: don't crash mid-manifest."""
        unknown = uuid.uuid4()
        bundle = build_user_export(db_session, user_id=unknown)
        assert bundle.sections["user"]["count"] == 0
        assert bundle.sections["owned_projects"]["count"] == 0

    def test_respects_row_cap(self, db_session: Session) -> None:
        """max_rows_per_table caps output and flips the
        truncated flag. Using api_keys since they're cheap to
        seed."""
        u = _seed_user(db_session, "cap@t.local")
        for i in range(5):
            db_session.add(
                ApiKey(
                    user_id=u.id,
                    name=f"key-{i}",
                    key_hash=f"{i:064}",
                    key_prefix=f"exk_{i:04}",
                    created_by=u.id,
                )
            )
        db_session.commit()
        bundle = build_user_export(db_session, user_id=u.id, max_rows_per_table=3)
        assert bundle.sections["api_keys"]["count"] == 3
        assert bundle.sections["api_keys"]["truncated"] is True
        assert bundle.truncated_any is True

    def test_conversation_coverage(self, db_session: Session) -> None:
        """Confirms the conversation model flows through the
        bundle — cross-checks that different model types work,
        not just Project. Conversations require a project, so
        seed a project first."""
        u = _seed_user(db_session, "conv@t.local")
        proj = Project(name="conv-host", owner_id=u.id)
        db_session.add(proj)
        db_session.commit()
        db_session.add(Conversation(user_id=u.id, project_id=proj.id, title="test chat"))
        db_session.commit()
        bundle = build_user_export(db_session, user_id=u.id)
        assert bundle.sections["conversations"]["count"] == 1

    def test_manifest_override(self, db_session: Session) -> None:
        """Passing a narrow manifest runs only those specs —
        used internally for testing, useful for future
        paginated-export work."""
        u = _seed_user(db_session, "narrow@t.local")
        bundle = build_user_export(
            db_session,
            user_id=u.id,
            manifest=(ExportSpec(User, "id", "user"),),
        )
        assert list(bundle.sections.keys()) == ["user"]
        assert bundle.sections["user"]["count"] == 1

    def test_duplicate_label_raises(self, db_session: Session) -> None:
        u = _seed_user(db_session, "dup@t.local")
        with pytest.raises(ValueError, match="duplicate export label"):
            build_user_export(
                db_session,
                user_id=u.id,
                manifest=(
                    ExportSpec(User, "id", "user"),
                    ExportSpec(Project, "owner_id", "user"),  # label collision
                ),
            )

    def test_secrets_excluded_from_user_row(self, db_session: Session) -> None:
        """Regression guard: ``hashed_password`` + ``external_id``
        must NEVER appear in a portability bundle, even though
        the ORM row carries them. ``UserRead`` excludes them in
        every other API surface; the export sidesteps that
        read-schema by construction, so the exclusion MUST be
        spec-level."""
        u = _seed_user(db_session, "secret-probe@t.local")
        bundle = build_user_export(db_session, user_id=u.id)
        row = bundle.sections["user"]["rows"][0]
        assert "hashed_password" not in row
        assert "external_id" not in row
        # Sanity: non-secret fields still present so the export
        # hasn't silently dropped EVERYTHING.
        assert row["email"] == "secret-probe@t.local"

    def test_messages_included_via_custom_query(self, db_session: Session) -> None:
        """Chat messages are scoped indirectly through
        Conversation; the custom-query spec ensures they still
        land in the bundle. The content of a user's chats is
        arguably the most GDPR-portability-relevant payload."""
        from backend.models.communications.conversations import Conversation, Message

        u = _seed_user(db_session, "msg@t.local")
        proj = Project(name="msg-host", owner_id=u.id)
        db_session.add(proj)
        db_session.commit()
        conv = Conversation(user_id=u.id, project_id=proj.id, title="chat")
        db_session.add(conv)
        db_session.commit()
        db_session.add(
            Message(
                conversation_id=conv.id,
                role="user",
                content="hello from the past",
            )
        )
        db_session.commit()

        bundle = build_user_export(db_session, user_id=u.id)
        msgs = bundle.sections["messages"]["rows"]
        assert len(msgs) == 1
        assert msgs[0]["content"] == "hello from the past"

    def test_serialization_is_json_safe(self, db_session: Session) -> None:
        """``rows`` must be JSON-dumpable. ``model_dump(mode='json')``
        emits ISO timestamps + UUID strings, but a future
        regression where a row sneaks bytes/datetime objects
        in would break portability."""
        import json

        u = _seed_user(db_session, "json@t.local")
        db_session.add(Project(name="json-probe", owner_id=u.id))
        db_session.commit()
        bundle = build_user_export(db_session, user_id=u.id)
        # Round-trip through json to prove it's fully JSON-safe.
        serialized = json.dumps(bundle.sections)
        assert "json-probe" in serialized
