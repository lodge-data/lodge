"""Signing in again with Google to confirm it is you, from a live Lodge session."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlmodel import Session, select

from backend.api.auth import external_signin
from backend.api.auth import google as google_routes
from backend.api.auth.external_signin import SignInContext
from backend.core.auth import tokens
from backend.core.auth.google.accounts import GoogleAccountRefused
from backend.core.auth.google.signin import GoogleIdentity
from backend.core.middleware.principal_context import principal_scope
from backend.models.access.users import User
from backend.models.tenants.tenants import Tenant

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("native_scratch_for_small_tests")]

REQUEST = SimpleNamespace(client=SimpleNamespace(host="203.0.113.9"), headers={})


@pytest.fixture
def lodge(
    db_session: Session, session_factory, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Session]:
    monkeypatch.setattr("backend.app_database.session_factory", session_factory)
    monkeypatch.setattr(external_signin, "get_session", session_factory)
    with principal_scope(None):
        yield db_session


def _account(session: Session, **fields: object) -> User:
    tenant = Tenant(name=f"Mill {uuid.uuid4().hex[:6]}", slug=f"mill-{uuid.uuid4().hex[:8]}")
    session.add(tenant)
    session.flush()
    user = User(
        email=f"dana-{uuid.uuid4().hex[:8]}@gmail.com",
        display_name="Dana Ruiz",
        is_active=True,
        tenant_id=tenant.id,
        **fields,
    )
    session.add(user)
    session.commit()
    return user


def _google(email: str, subject: str) -> GoogleIdentity:
    return GoogleIdentity(
        subject=subject, email=email, display_name="Dana Ruiz", hosted_domain=None
    )


def _reauth(requester: User | None, next_path: str = "/settings/account") -> SignInContext:
    return SignInContext(
        next_path=next_path,
        intent="reauth",
        reauth_user_id=str(requester.id) if requester else None,
    )


def test_the_signed_in_account_returns_to_settings_with_a_proof_and_no_new_session(
    lodge: Session,
) -> None:
    subject = uuid.uuid4().hex
    user = _account(lodge, auth_provider="google", external_id=subject)

    signed_in = google_routes._sign_in(
        _google(user.email, subject), _reauth(user, next_path="/projects"), REQUEST
    )

    path, proof = signed_in.landing_path.split("#reauth=")
    assert path == "/settings/account"
    assert signed_in.token is None
    payload = tokens.decode_auth_token(proof)
    assert payload["token_type"] == "reauth"
    assert (payload["sub"], payload["provider"]) == (str(user.id), "google")


def test_a_different_google_account_is_refused(lodge: Session) -> None:
    requester = _account(lodge, auth_provider="google", external_id=uuid.uuid4().hex)
    other_subject = uuid.uuid4().hex
    other = _account(lodge, auth_provider="google", external_id=other_subject)

    with pytest.raises(GoogleAccountRefused) as refused:
        google_routes._sign_in(_google(other.email, other_subject), _reauth(requester), REQUEST)

    assert refused.value.code == "reauth_mismatch"


def test_reauth_never_creates_an_organization(lodge: Session) -> None:
    requester = _account(lodge, auth_provider="google", external_id=uuid.uuid4().hex)
    email = f"nobody-{uuid.uuid4().hex[:8]}@gmail.com"

    with pytest.raises(GoogleAccountRefused) as refused:
        google_routes._sign_in(_google(email, uuid.uuid4().hex), _reauth(requester), REQUEST)

    assert refused.value.code == "no_account"
    assert lodge.exec(select(User).where(User.email == email)).first() is None


def test_a_reauth_without_a_requester_is_refused(lodge: Session) -> None:
    subject = uuid.uuid4().hex
    user = _account(lodge, auth_provider="google", external_id=subject)

    with pytest.raises(GoogleAccountRefused) as refused:
        google_routes._sign_in(_google(user.email, subject), _reauth(None), REQUEST)

    assert refused.value.code == "reauth_mismatch"


async def test_starting_a_reauth_needs_a_live_lodge_session() -> None:
    signed_out = SimpleNamespace(query_params={"intent": "reauth"}, cookies={})
    plain_signin = SimpleNamespace(query_params={"intent": "signin"}, cookies={})

    with pytest.raises(HTTPException) as refused:
        await external_signin.reauth_requester(signed_out)

    assert refused.value.status_code == 401
    assert await external_signin.reauth_requester(plain_signin) is None


def test_a_refused_reauth_returns_to_account_settings() -> None:
    redirect = external_signin.login_refusal_redirect("google", "reauth_mismatch", "reauth")

    assert redirect.headers["location"].endswith(
        "/settings/account?reauth_error=google_reauth_mismatch"
    )
