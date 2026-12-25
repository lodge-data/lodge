"""Which Lodge account a Microsoft identity may sign in to or link with."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.api.auth.external_signin import SignInContext
from backend.core.auth.microsoft.accounts import (
    AUTH_PROVIDER,
    MicrosoftAccountRefused,
    resolve_signin_user,
)
from backend.core.auth.microsoft.entra_tokens import MicrosoftIdentity
from backend.models.access.mfa import MfaCredential
from backend.models.access.users import User
from backend.models.tenants.oidc_configs import TenantOidcConfig
from backend.models.tenants.tenants import Tenant

pytestmark = pytest.mark.integration

ENTRA_TENANT = "22222222-2222-2222-2222-222222222222"


def _identity(email: str, *, verified: bool = True, oid: str | None = None) -> MicrosoftIdentity:
    return MicrosoftIdentity(
        tenant_id=ENTRA_TENANT,
        object_id=oid or uuid.uuid4().hex,
        display_name="Dana Ruiz",
        email=email,
        verified_email=email if verified else None,
    )


def _tenant(session: Session) -> Tenant:
    tenant = Tenant(name=f"Plant {uuid.uuid4().hex[:6]}", slug=f"plant-{uuid.uuid4().hex[:8]}")
    session.add(tenant)
    session.flush()
    return tenant


def _user(session: Session, email: str, **fields: object) -> User:
    user = User(
        email=email,
        display_name="Before",
        is_active=True,
        tenant_id=_tenant(session).id,
        **fields,
    )
    session.add(user)
    session.flush()
    return user


def _email() -> str:
    return f"dana-{uuid.uuid4().hex[:8]}@plant.example"


def test_linked_identity_signs_in(db_session: Session) -> None:
    identity = _identity(_email())
    user = _user(
        db_session, identity.email, auth_provider=AUTH_PROVIDER, external_id=identity.subject
    )

    resolved, linked_now = resolve_signin_user(db_session, identity)

    assert resolved.id == user.id
    assert linked_now is False
    assert resolved.display_name == "Dana Ruiz"


def test_verified_email_links_a_password_account(db_session: Session) -> None:
    email = _email()
    user = _user(db_session, email)

    resolved, linked_now = resolve_signin_user(db_session, _identity(email.upper()))

    assert resolved.id == user.id
    assert linked_now is True
    assert resolved.auth_provider == AUTH_PROVIDER
    assert resolved.external_id.startswith(f"{ENTRA_TENANT}:")


def test_same_email_in_another_entra_tenant_does_not_reuse_the_link(db_session: Session) -> None:
    email = _email()
    first = _identity(email)
    _user(db_session, email, auth_provider=AUTH_PROVIDER, external_id=first.subject)
    impostor = MicrosoftIdentity(
        tenant_id="55555555-5555-5555-5555-555555555555",
        object_id=first.object_id,
        display_name="Someone",
        email=email,
        verified_email=email,
    )

    with pytest.raises(MicrosoftAccountRefused) as refused:
        resolve_signin_user(db_session, impostor)
    assert refused.value.code == "other_provider"


@pytest.mark.parametrize(
    ("setup", "reason"),
    [
        ("unverified", "email_unverified"),
        ("no_account", "no_account"),
        ("oidc_account", "other_provider"),
        ("deactivated", "user_deactivated"),
        ("totp", "two_step_enabled"),
    ],
)
def test_unsafe_links_are_refused(db_session: Session, setup: str, reason: str) -> None:
    email = _email()
    identity = _identity(email, verified=setup != "unverified")
    if setup == "oidc_account":
        _user(db_session, email, auth_provider="oidc", external_id="okta-sub")
    elif setup == "deactivated":
        user = _user(db_session, email)
        user.is_active = False
        db_session.add(user)
    elif setup == "totp":
        user = _user(db_session, email)
        db_session.add(
            MfaCredential(
                user_id=user.id, secret_encrypted="x", confirmed_at=datetime.now(timezone.utc)
            )
        )
    elif setup != "no_account":
        _user(db_session, email)
    db_session.flush()

    with pytest.raises(MicrosoftAccountRefused) as refused:
        resolve_signin_user(db_session, identity)
    assert refused.value.code == reason


def test_organization_with_its_own_sso_is_refused(db_session: Session) -> None:
    email = _email()
    user = _user(db_session, email)
    db_session.add(
        TenantOidcConfig(
            tenant_id=user.tenant_id,
            provider_url="https://plant.okta.example",
            client_id="client",
            client_secret_encrypted="encrypted",
            provider_name="Okta",
            enabled=True,
        )
    )
    db_session.flush()

    with pytest.raises(MicrosoftAccountRefused) as refused:
        resolve_signin_user(db_session, _identity(email))
    assert refused.value.code == "organization_sso"


@pytest.fixture
def routes_on_test_db(db_session: Session, monkeypatch: pytest.MonkeyPatch):
    from contextlib import contextmanager

    from backend.api.auth import external_signin
    from backend.api.auth import microsoft as routes

    @contextmanager
    def _session():
        with Session(bind=db_session.get_bind(), join_transaction_mode="create_savepoint") as s:
            yield s

    monkeypatch.setattr(external_signin, "get_session", _session)
    return routes


def test_first_sign_in_links_audits_and_issues_a_session(
    db_session: Session, routes_on_test_db
) -> None:
    from types import SimpleNamespace

    from sqlmodel import select

    from backend.models.audit.logs import AuditLog as AuditEvent

    email = _email()
    user = _user(db_session, email)
    db_session.flush()
    identity = _identity(email)
    request = SimpleNamespace(client=SimpleNamespace(host="203.0.113.7"), headers={})

    signed_in = routes_on_test_db._sign_in(identity, SignInContext(next_path="/home"), request)

    assert signed_in.token.access_token and signed_in.token.refresh_token
    assert signed_in.landing_path == "/home"
    db_session.expire_all()
    linked = db_session.get(User, user.id)
    assert linked.external_id == identity.subject
    verbs = set(
        db_session.exec(
            select(AuditEvent.event_type).where(AuditEvent.actor_user_id == user.id)
        ).all()
    )
    assert {"auth.microsoft.linked", "login.success"} <= verbs


def test_refused_sign_in_is_audited_and_links_nothing(
    db_session: Session, routes_on_test_db
) -> None:
    from types import SimpleNamespace

    from sqlmodel import select

    from backend.models.audit.logs import AuditLog as AuditEvent

    email = _email()
    user = _user(db_session, email, auth_provider="oidc", external_id="okta-sub")
    db_session.flush()
    request = SimpleNamespace(client=None, headers={})

    with pytest.raises(MicrosoftAccountRefused) as refused:
        routes_on_test_db._sign_in(_identity(email), SignInContext(), request)
    assert refused.value.code == "other_provider"

    db_session.expire_all()
    assert db_session.get(User, user.id).external_id == "okta-sub"
    rejected = db_session.exec(
        select(AuditEvent).where(
            AuditEvent.event_type == "auth.microsoft.rejected", AuditEvent.actor_email == email
        )
    ).first()
    assert rejected is not None


@pytest.mark.parametrize("protection", ["totp", "organization_sso"])
def test_linked_account_is_refused_once_a_protection_is_turned_on(
    db_session: Session, protection: str
) -> None:
    identity = _identity(_email())
    user = _user(
        db_session, identity.email, auth_provider=AUTH_PROVIDER, external_id=identity.subject
    )
    if protection == "totp":
        db_session.add(
            MfaCredential(
                user_id=user.id, secret_encrypted="x", confirmed_at=datetime.now(timezone.utc)
            )
        )
    else:
        db_session.add(
            TenantOidcConfig(
                tenant_id=user.tenant_id,
                provider_url="https://plant.okta.example",
                client_id="client",
                client_secret_encrypted="encrypted",
                enabled=True,
            )
        )
    db_session.flush()

    with pytest.raises(MicrosoftAccountRefused) as refused:
        resolve_signin_user(db_session, identity)
    assert refused.value.code == {"totp": "two_step_enabled"}.get(protection, protection)
