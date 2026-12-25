"""Unit tests for the service-account service helpers."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.modules.service_accounts import (
    ServiceAccountNotFoundError,
    create_service_account,
    deactivate_service_account,
    get_service_account,
    list_service_accounts,
    update_service_account,
)

pytestmark = pytest.mark.unit


class TestCreate:
    def test_populates_fields(self, db_session: Session) -> None:
        actor = uuid.uuid4()
        row = create_service_account(
            db_session,
            name="ci-runner",
            description="GitHub Actions integration",
            created_by=actor,
        )
        assert row.name == "ci-runner"
        assert row.description == "GitHub Actions integration"
        assert row.created_by == actor
        assert row.deactivated_at is None

    def test_description_optional(self, db_session: Session) -> None:
        row = create_service_account(
            db_session,
            name="bare",
            description=None,
            created_by=uuid.uuid4(),
        )
        assert row.description is None


class TestGet:
    def test_hides_deactivated(self, db_session: Session) -> None:
        row = create_service_account(
            db_session,
            name="gone",
            description=None,
            created_by=uuid.uuid4(),
        )
        db_session.commit()
        deactivate_service_account(db_session, service_account_id=row.id)
        db_session.commit()
        # Default: hidden.
        assert get_service_account(db_session, service_account_id=row.id) is None
        # Opt-in visible.
        found = get_service_account(
            db_session,
            service_account_id=row.id,
            include_deactivated=True,
        )
        assert found is not None and found.deactivated_at is not None

    def test_unknown_returns_none(self, db_session: Session) -> None:
        assert get_service_account(db_session, service_account_id=uuid.uuid4()) is None


class TestUpdate:
    def test_renames(self, db_session: Session) -> None:
        row = create_service_account(
            db_session,
            name="old",
            description="before",
            created_by=uuid.uuid4(),
        )
        db_session.commit()
        updated = update_service_account(
            db_session,
            service_account_id=row.id,
            name="new",
        )
        assert updated.name == "new"
        # Unchanged fields preserved.
        assert updated.description == "before"

    def test_empty_description_clears(self, db_session: Session) -> None:
        row = create_service_account(
            db_session,
            name="clear-probe",
            description="present",
            created_by=uuid.uuid4(),
        )
        db_session.commit()
        updated = update_service_account(
            db_session,
            service_account_id=row.id,
            description="",
        )
        assert updated.description is None

    def test_missing_raises(self, db_session: Session) -> None:
        with pytest.raises(ServiceAccountNotFoundError):
            update_service_account(
                db_session,
                service_account_id=uuid.uuid4(),
                name="x",
            )

    def test_deactivated_raises(self, db_session: Session) -> None:
        row = create_service_account(
            db_session,
            name="will-deactivate",
            description=None,
            created_by=uuid.uuid4(),
        )
        db_session.commit()
        deactivate_service_account(db_session, service_account_id=row.id)
        db_session.commit()
        with pytest.raises(ServiceAccountNotFoundError):
            update_service_account(
                db_session,
                service_account_id=row.id,
                name="rename-after-deactivate",
            )


class TestDeactivate:
    def test_marks_timestamp(self, db_session: Session) -> None:
        row = create_service_account(
            db_session,
            name="to-deactivate",
            description=None,
            created_by=uuid.uuid4(),
        )
        db_session.commit()
        deactivated = deactivate_service_account(db_session, service_account_id=row.id)
        assert deactivated.deactivated_at is not None

    def test_double_deactivate_raises(self, db_session: Session) -> None:
        row = create_service_account(
            db_session,
            name="double",
            description=None,
            created_by=uuid.uuid4(),
        )
        db_session.commit()
        deactivate_service_account(db_session, service_account_id=row.id)
        db_session.commit()
        with pytest.raises(ServiceAccountNotFoundError):
            deactivate_service_account(db_session, service_account_id=row.id)


class TestParseActorGuard:
    """parse_actor must reject service-account principals so a
    service-account-owned key can't stamp audit/grant rows that
    treat the actor UUID as a users.id FK."""

    def test_rejects_service_account_principal(self) -> None:
        from fastapi import HTTPException

        from backend.api.deps import parse_actor
        from backend.core.auth.base import AuthUser

        sa_user = AuthUser(
            user_id=str(uuid.uuid4()),
            email="svc-x@service.lodge.local",
            display_name="svc:x",
            is_admin=False,
            principal_kind="service_account",
        )
        with pytest.raises(HTTPException) as exc:
            parse_actor(sa_user)
        assert exc.value.status_code == 403

    def test_accepts_user_principal(self) -> None:
        from backend.api.deps import parse_actor
        from backend.core.auth.base import AuthUser

        uid = uuid.uuid4()
        user = AuthUser(
            user_id=str(uid),
            email="real@user.com",
            display_name="Real",
            is_admin=False,
            # principal_kind default = "user"
        )
        assert parse_actor(user) == uid


class TestList:
    def test_hides_deactivated_by_default(self, db_session: Session) -> None:
        actor = uuid.uuid4()
        active = create_service_account(
            db_session, name="active-probe", description=None, created_by=actor
        )
        dead = create_service_account(
            db_session, name="dead-probe", description=None, created_by=actor
        )
        db_session.commit()
        deactivate_service_account(db_session, service_account_id=dead.id)
        db_session.commit()
        ids = {r.id for r in list_service_accounts(db_session)}
        assert active.id in ids
        assert dead.id not in ids
        # Include-deactivated reveals both.
        ids_all = {r.id for r in list_service_accounts(db_session, include_deactivated=True)}
        assert dead.id in ids_all
