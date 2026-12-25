"""Env-driven first-admin bootstrap."""

from __future__ import annotations

import pytest
from sqlmodel import select

from backend.config import settings
from backend.core.auth.bootstrap_admin import ensure_bootstrap_admin
from backend.models.access.password_tokens import PasswordSetupToken
from backend.models.access.users import User

pytestmark = pytest.mark.unit


def test_noop_when_env_unset(db_session, monkeypatch) -> None:
    monkeypatch.setattr(settings, "bootstrap_admin_email", "")

    before = set(db_session.exec(select(User.id)).all())

    assert ensure_bootstrap_admin(db_session) is None
    assert set(db_session.exec(select(User.id)).all()) == before


def test_creates_system_admin_with_setup_token(db_session, monkeypatch) -> None:
    monkeypatch.setattr(settings, "bootstrap_admin_email", "Boss@Customer.Test")

    user = ensure_bootstrap_admin(db_session)

    assert user is not None
    assert user.email == "boss@customer.test"
    assert user.is_admin is True
    assert user.tenant_id is None
    assert user.hashed_password is None
    assert user.force_password_change is True
    token = db_session.exec(
        select(PasswordSetupToken).where(PasswordSetupToken.user_id == user.id)
    ).one()
    assert token.used_at is None


def test_restart_reissues_token_while_passwordless(db_session, monkeypatch) -> None:
    monkeypatch.setattr(settings, "bootstrap_admin_email", "boss@customer.test")
    user = ensure_bootstrap_admin(db_session)
    assert user is not None

    assert ensure_bootstrap_admin(db_session) is None

    tokens = db_session.exec(
        select(PasswordSetupToken).where(PasswordSetupToken.user_id == user.id)
    ).all()
    # The first token is expired by the reissue; exactly one stays live.
    assert len(tokens) == 2
    assert sum(1 for t in tokens if t.used_at is None) == 1


def test_never_touches_a_provisioned_deployment(db_session, monkeypatch) -> None:
    monkeypatch.setattr(settings, "bootstrap_admin_email", "boss@customer.test")
    db_session.add(
        User(
            email="existing@customer.test",
            display_name="Existing Admin",
            is_admin=True,
            is_active=True,
            hashed_password="x",
        )
    )
    db_session.commit()

    assert ensure_bootstrap_admin(db_session) is None
    assert db_session.exec(select(User).where(User.email == "boss@customer.test")).first() is None


def test_refuses_to_promote_existing_non_admin(db_session, monkeypatch) -> None:
    monkeypatch.setattr(settings, "bootstrap_admin_email", "user@customer.test")
    db_session.add(
        User(
            email="user@customer.test",
            display_name="Plain User",
            is_admin=False,
            hashed_password="x",
        )
    )
    db_session.commit()

    assert ensure_bootstrap_admin(db_session) is None
    db_session.expire_all()
    user = db_session.exec(select(User).where(User.email == "user@customer.test")).one()
    assert user.is_admin is False
