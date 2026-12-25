"""Tests for the asset_permissions override table + effective_asset_role."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.assets.permissions import AssetPermission
from backend.modules.assets import AssetKind
from backend.modules.permissions import (
    UnknownProjectRoleError,
    effective_asset_role,
    get_asset_override,
    list_asset_overrides,
    overrides_for_user,
    remove_asset_override,
    set_asset_override,
)
from backend.modules.permissions.role_lookup import (
    UnknownRoleError,
    key_for_role_id,
    role_id_for_key,
)

pytestmark = pytest.mark.unit


def _user(db_session: Session, email: str) -> User:
    from backend.core.auth.local import hash_password

    u = User(
        id=uuid.uuid4(),
        email=email,
        display_name=email.split("@")[0],
        hashed_password=hash_password("pw"),
        is_admin=False,
        is_active=True,
    )
    db_session.add(u)
    db_session.commit()
    db_session.refresh(u)
    return u


class TestSetOverride:
    def test_creates_row(self, db_session: Session, normal_user: User) -> None:
        asset_id = uuid.uuid4()
        row = set_asset_override(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            user_id=normal_user.id,
            role="editor",
        )
        db_session.commit()
        assert row.asset_kind == "document"
        assert row.asset_id == asset_id
        assert row.user_id == normal_user.id
        assert key_for_role_id(db_session, row.role_id) == "editor"

    def test_accepts_string_kind(self, db_session: Session, normal_user: User) -> None:
        row = set_asset_override(
            db_session,
            asset_kind="entity",
            asset_id=uuid.uuid4(),
            user_id=normal_user.id,
            role="viewer",
        )
        db_session.commit()
        assert row.asset_kind == "entity"

    def test_upsert_updates_role(self, db_session: Session, normal_user: User) -> None:
        asset_id = uuid.uuid4()
        set_asset_override(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            user_id=normal_user.id,
            role="viewer",
        )
        db_session.commit()
        row = set_asset_override(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            user_id=normal_user.id,
            role="admin",
        )
        db_session.commit()
        assert key_for_role_id(db_session, row.role_id) == "admin"
        assert (
            len(list_asset_overrides(db_session, asset_kind=AssetKind.DOCUMENT, asset_id=asset_id))
            == 1
        )

    def test_same_role_is_noop(self, db_session: Session, normal_user: User) -> None:
        asset_id = uuid.uuid4()
        first = set_asset_override(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            user_id=normal_user.id,
            role="editor",
        )
        db_session.commit()
        stamp = first.updated_at
        second = set_asset_override(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            user_id=normal_user.id,
            role="editor",
        )
        db_session.commit()
        assert second.id == first.id
        assert second.updated_at == stamp

    def test_records_added_by(
        self,
        db_session: Session,
        normal_user: User,
        admin_user: User,
    ) -> None:
        row = set_asset_override(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=uuid.uuid4(),
            user_id=normal_user.id,
            role="viewer",
            added_by=admin_user.id,
        )
        db_session.commit()
        assert row.added_by == admin_user.id

    def test_unknown_role_raises(self, db_session: Session, normal_user: User) -> None:
        with pytest.raises(UnknownProjectRoleError):
            set_asset_override(
                db_session,
                asset_kind=AssetKind.DOCUMENT,
                asset_id=uuid.uuid4(),
                user_id=normal_user.id,
                role="overlord",
            )


class TestRemove:
    def test_removes_existing(self, db_session: Session, normal_user: User) -> None:
        asset_id = uuid.uuid4()
        set_asset_override(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            user_id=normal_user.id,
            role="editor",
        )
        db_session.commit()
        assert (
            remove_asset_override(
                db_session,
                asset_kind=AssetKind.DOCUMENT,
                asset_id=asset_id,
                user_id=normal_user.id,
            )
            is True
        )
        db_session.commit()

    def test_returns_false_when_missing(self, db_session: Session, normal_user: User) -> None:
        assert (
            remove_asset_override(
                db_session,
                asset_kind=AssetKind.DOCUMENT,
                asset_id=uuid.uuid4(),
                user_id=normal_user.id,
            )
            is False
        )


class TestLookups:
    def test_get_override_present(self, db_session: Session, normal_user: User) -> None:
        asset_id = uuid.uuid4()
        set_asset_override(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            user_id=normal_user.id,
            role="editor",
        )
        db_session.commit()
        assert (
            get_asset_override(
                db_session,
                asset_kind=AssetKind.DOCUMENT,
                asset_id=asset_id,
                user_id=normal_user.id,
            )
            == "editor"
        )

    def test_get_override_missing(self, db_session: Session, normal_user: User) -> None:
        assert (
            get_asset_override(
                db_session,
                asset_kind=AssetKind.DOCUMENT,
                asset_id=uuid.uuid4(),
                user_id=normal_user.id,
            )
            is None
        )

    def test_list_multiple_users(self, db_session: Session) -> None:
        asset_id = uuid.uuid4()
        u1 = _user(db_session, "o1@test.local")
        u2 = _user(db_session, "o2@test.local")
        set_asset_override(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            user_id=u1.id,
            role="viewer",
        )
        set_asset_override(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            user_id=u2.id,
            role="admin",
        )
        db_session.commit()
        rows = list_asset_overrides(db_session, asset_kind=AssetKind.DOCUMENT, asset_id=asset_id)
        assert {r.user_id for r in rows} == {u1.id, u2.id}

    def test_overrides_for_user_scope(self, db_session: Session, normal_user: User) -> None:
        other = _user(db_session, "other@test.local")
        set_asset_override(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=uuid.uuid4(),
            user_id=normal_user.id,
            role="viewer",
        )
        set_asset_override(
            db_session,
            asset_kind=AssetKind.ENTITY,
            asset_id=uuid.uuid4(),
            user_id=other.id,
            role="admin",
        )
        db_session.commit()
        mine = overrides_for_user(db_session, normal_user.id)
        assert len(mine) == 1
        assert mine[0].user_id == normal_user.id


class TestEffectiveAssetRole:
    def test_no_project_no_override(self, db_session: Session, normal_user: User) -> None:
        assert (
            effective_asset_role(
                db_session,
                asset_kind=AssetKind.DOCUMENT,
                asset_id=uuid.uuid4(),
                user_id=normal_user.id,
                project_role=None,
            )
            is None
        )

    def test_project_role_only(self, db_session: Session, normal_user: User) -> None:
        assert (
            effective_asset_role(
                db_session,
                asset_kind=AssetKind.DOCUMENT,
                asset_id=uuid.uuid4(),
                user_id=normal_user.id,
                project_role="viewer",
            )
            == "viewer"
        )

    def test_override_only(self, db_session: Session, normal_user: User) -> None:
        asset_id = uuid.uuid4()
        set_asset_override(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            user_id=normal_user.id,
            role="editor",
        )
        db_session.commit()
        assert (
            effective_asset_role(
                db_session,
                asset_kind=AssetKind.DOCUMENT,
                asset_id=asset_id,
                user_id=normal_user.id,
                project_role=None,
            )
            == "editor"
        )

    def test_override_elevates_project_role(self, db_session: Session, normal_user: User) -> None:
        asset_id = uuid.uuid4()
        set_asset_override(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            user_id=normal_user.id,
            role="admin",
        )
        db_session.commit()
        assert (
            effective_asset_role(
                db_session,
                asset_kind=AssetKind.DOCUMENT,
                asset_id=asset_id,
                user_id=normal_user.id,
                project_role="viewer",
            )
            == "admin"
        )

    def test_override_cannot_downgrade(self, db_session: Session, normal_user: User) -> None:
        # Project admin holds asset-level viewer override — the override
        # is intentionally ignored; overrides elevate only.
        asset_id = uuid.uuid4()
        set_asset_override(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            user_id=normal_user.id,
            role="viewer",
        )
        db_session.commit()
        assert (
            effective_asset_role(
                db_session,
                asset_kind=AssetKind.DOCUMENT,
                asset_id=asset_id,
                user_id=normal_user.id,
                project_role="admin",
            )
            == "admin"
        )

    def test_unknown_project_role_raises(self, db_session: Session, normal_user: User) -> None:
        with pytest.raises(UnknownProjectRoleError):
            effective_asset_role(
                db_session,
                asset_kind=AssetKind.DOCUMENT,
                asset_id=uuid.uuid4(),
                user_id=normal_user.id,
                project_role="overlord",
            )

    def test_override_equal_role_returns_project(
        self, db_session: Session, normal_user: User
    ) -> None:
        asset_id = uuid.uuid4()
        set_asset_override(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            user_id=normal_user.id,
            role="editor",
        )
        db_session.commit()
        assert (
            effective_asset_role(
                db_session,
                asset_kind=AssetKind.DOCUMENT,
                asset_id=asset_id,
                user_id=normal_user.id,
                project_role="editor",
            )
            == "editor"
        )


class TestConstraints:
    def test_unique_per_asset_user(self, db_session: Session, normal_user: User) -> None:
        asset_id = uuid.uuid4()
        db_session.add(
            AssetPermission(
                asset_kind="document",
                asset_id=asset_id,
                user_id=normal_user.id,
                role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
            )
        )
        db_session.commit()
        db_session.add(
            AssetPermission(
                asset_kind="document",
                asset_id=asset_id,
                user_id=normal_user.id,
                role_id=role_id_for_key(db_session, key="admin", tenant_id=None),
            )
        )
        with pytest.raises(IntegrityError):
            db_session.commit()
        db_session.rollback()

    def test_an_unrecognized_role_name_is_refused_at_the_lookup(
        self, db_session: Session, normal_user: User
    ) -> None:
        """The CHECK constraint's job, at its new home.

        The grant used to store the role NAME under a
        ``CHECK (role IN ('viewer','editor','admin'))``. It stores ``role_id``
        now, so the name is refused one step earlier -- resolving it is what
        fails, and it fails before anything is added to the session rather than
        at commit.
        """
        with pytest.raises(UnknownRoleError):
            role_id_for_key(db_session, key="king", tenant_id=None)

    def test_a_role_id_that_names_no_role_is_refused_by_the_database(
        self, db_session: Session, normal_user: User
    ) -> None:
        """The other half: the FK is the constraint the CHECK used to be.

        The lookup guards callers that go through it. This pins the guarantee for
        one that does not -- a raw id can no more be stored than a bad name could,
        which is what makes ``role_id`` a single source of truth rather than a
        column anyone may write.
        """
        db_session.add(
            AssetPermission(
                asset_kind="document",
                asset_id=uuid.uuid4(),
                user_id=normal_user.id,
                role_id=uuid.uuid4(),
            )
        )
        with pytest.raises(IntegrityError):
            db_session.commit()
        db_session.rollback()
