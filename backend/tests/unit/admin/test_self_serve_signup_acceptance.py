"""Operator acceptance of a verified legacy request (managed organizations) and its recovery."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.tenants.self_serve import SelfServeSignupError
from backend.modules.tenants.self_serve_managed import accept_and_provision
from backend.tests.support.self_serve_signup import (
    ACCEPTING_ADMIN_EMAIL,
    ACCEPTING_ADMIN_ID,
    configure_self_serve_signup,
    legacy_verified_request,
    register_accepting_admin,
    request_signup,
    signup_tenants,
)

pytestmark = pytest.mark.unit


def test_an_operator_accepts_a_verified_request_as_a_managed_organization(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    session_factory,
) -> None:
    configure_self_serve_signup(monkeypatch)
    monkeypatch.setattr("backend.app_database.session_factory", session_factory)
    register_accepting_admin(db_session)
    signup = legacy_verified_request(db_session)
    assert len(db_session.exec(signup_tenants()).all()) == 0

    _row, user, setup_path, _token = accept_and_provision(
        db_session,
        signup_id=signup.id,
        accepted_by_user_id=ACCEPTING_ADMIN_ID,
        accepted_by_email=ACCEPTING_ADMIN_EMAIL,
    )

    assert len(db_session.exec(signup_tenants()).all()) == 1
    assert len(db_session.exec(select(User).where(User.id == signup.user_id)).all()) == 1
    assert len(db_session.exec(select(Project).where(Project.id == signup.project_id)).all()) == 1
    assert user.hashed_password is None and user.auth_provider == "local"
    assert setup_path.startswith("/set-password?token=")
    assert signup.welcome_email_sent_at is None and signup.plan is None


def test_failed_provision_removes_committed_partial_tenant_and_preserves_request(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure_self_serve_signup(monkeypatch)
    signup = legacy_verified_request(db_session)

    def _fail_after_commit(session: Session, **_kwargs) -> None:
        session.commit()
        raise RuntimeError("forced project provisioning failure")

    monkeypatch.setattr("backend.modules.tenants.organization.add_member", _fail_after_commit)

    with pytest.raises(RuntimeError, match="forced project provisioning failure"):
        accept_and_provision(
            db_session,
            signup_id=signup.id,
            accepted_by_user_id=ACCEPTING_ADMIN_ID,
            accepted_by_email=ACCEPTING_ADMIN_EMAIL,
        )

    db_session.refresh(signup)
    assert signup.status == "accepted"
    assert signup.verified_at is not None
    assert signup.accepted_at is not None
    assert signup.tenant_id is None
    assert signup.user_id is None
    assert signup.project_id is None
    assert db_session.exec(signup_tenants()).first() is None
    assert db_session.exec(select(User).where(User.email == signup.email)).first() is None
    assert db_session.exec(select(Project)).first() is None


def test_unverified_request_cannot_be_accepted(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure_self_serve_signup(monkeypatch)
    signup, _token = request_signup(db_session)

    with pytest.raises(SelfServeSignupError, match="Only a verified"):
        accept_and_provision(
            db_session,
            signup_id=signup.id,
            accepted_by_user_id=ACCEPTING_ADMIN_ID,
            accepted_by_email=ACCEPTING_ADMIN_EMAIL,
        )

    assert db_session.exec(signup_tenants()).first() is None
    assert db_session.exec(select(User).where(User.email == signup.email)).first() is None
    assert db_session.exec(select(Project)).first() is None


def test_active_provisioning_request_cannot_be_accepted_again(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure_self_serve_signup(monkeypatch)
    signup = legacy_verified_request(db_session)
    signup.status = "provisioning"
    signup.updated_at = datetime.now(timezone.utc)
    db_session.add(signup)
    db_session.commit()

    with pytest.raises(SelfServeSignupError, match="already being created"):
        accept_and_provision(
            db_session,
            signup_id=signup.id,
            accepted_by_user_id=ACCEPTING_ADMIN_ID,
            accepted_by_email=ACCEPTING_ADMIN_EMAIL,
        )

    assert db_session.exec(signup_tenants()).first() is None
    assert db_session.exec(select(User).where(User.email == signup.email)).first() is None
    assert db_session.exec(select(Project)).first() is None


def test_stale_provisioning_request_enters_recovery(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure_self_serve_signup(monkeypatch)
    signup = legacy_verified_request(db_session)
    signup.status = "provisioning"
    signup.updated_at = datetime.now(timezone.utc) - timedelta(hours=1)
    db_session.add(signup)
    db_session.commit()

    def _recovery_reached(*_args, **_kwargs) -> None:
        raise RuntimeError("stale provisioning recovery reached")

    monkeypatch.setattr(
        "backend.modules.tenants.self_serve_managed._cleanup_failed_provision",
        _recovery_reached,
    )

    with pytest.raises(RuntimeError, match="stale provisioning recovery reached"):
        accept_and_provision(
            db_session,
            signup_id=signup.id,
            accepted_by_user_id=ACCEPTING_ADMIN_ID,
            accepted_by_email=ACCEPTING_ADMIN_EMAIL,
        )
