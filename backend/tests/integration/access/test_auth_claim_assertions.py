"""A runtime database credential cannot manufacture issuer-verified grant inputs."""

from __future__ import annotations

import json
import time
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.auth.verified_claims import record_issuer_verified_claims, signed_assertion
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.tenants.oidc_configs import TenantOidcConfig
from backend.tests.support.database_roles import owner_role

pytestmark = pytest.mark.integration
_ISSUER = "https://verified-issuer.example.test"


@pytest.fixture
def issuer_user(db_session: Session, normal_user: User, project) -> User:
    normal_user.tenant_id = project.tenant_id
    normal_user.auth_provider = "oidc"
    normal_user.external_id = "issuer-subject"
    db_session.add(normal_user)
    db_session.add(
        TenantOidcConfig(
            tenant_id=project.tenant_id,
            provider_url=_ISSUER,
            client_id="test-client",
            client_secret_encrypted="unused-by-assertion-verifier",
        )
    )
    db_session.flush()
    return normal_user


def _receipt(user: User, *, issuer: str = _ISSUER) -> tuple[str, str]:
    return signed_assertion(
        tenant_id=user.tenant_id,
        principal_kind="user",
        principal_id=str(user.id),
        issuer=issuer,
        subject=user.external_id or "",
        claims={"groups": ["coaches"], "name": "Zoë"},
    )


def _submit(session: Session, user: User, payload: str, signature: str) -> None:
    with tenant_scope(user.tenant_id), principal_scope(AccessPrincipal("user", str(user.id))):
        session.execute(
            text("SELECT lodge_record_verified_auth_claims(:payload, :signature)"),
            {"payload": payload, "signature": signature},
        )


def _refused(session: Session, user: User, payload: str, signature: str) -> None:
    with pytest.raises(DBAPIError) as error, session.begin_nested():
        _submit(session, user, payload, signature)
    assert error.value.orig.pgcode == "42501"


def test_verified_authentication_writes_complete_claims_but_runtime_cannot_read_the_key(
    db_session: Session, issuer_user: User
) -> None:
    record_issuer_verified_claims(
        db_session,
        issuer_user.tenant_id,
        "user",
        str(issuer_user.id),
        issuer=_ISSUER,
        subject=issuer_user.external_id or "",
        claims={"groups": ["coaches"]},
    )
    with owner_role(db_session):
        claims = db_session.execute(
            text("SELECT claims FROM principal_verified_claims WHERE principal_id=:id"),
            {"id": str(issuer_user.id)},
        ).scalar_one()
    assert claims == {"groups": ["coaches"]}
    for statement in (
        "SELECT key FROM lodge_private.auth_assertion_key",
        "SELECT * FROM lodge_private.auth_claim_receipts",
        "SELECT lodge_private.verify_auth_assertion('{}', '', 'anything')",
    ):
        with pytest.raises(DBAPIError) as error, db_session.begin_nested():
            db_session.execute(text(statement))
        assert error.value.orig.pgcode == "42501"


def test_forged_altered_and_replayed_claims_never_replace_verified_facts(
    db_session: Session, issuer_user: User
) -> None:
    payload, signature = _receipt(issuer_user)
    _refused(db_session, issuer_user, payload, "0" * 64)
    altered = json.loads(payload)
    altered["claims"] = {"groups": ["administrators"]}
    _refused(db_session, issuer_user, json.dumps(altered), signature)
    _submit(db_session, issuer_user, payload, signature)
    _refused(db_session, issuer_user, payload, signature)
    with owner_role(db_session):
        claims = db_session.execute(
            text("SELECT claims FROM principal_verified_claims WHERE principal_id=:id"),
            {"id": str(issuer_user.id)},
        ).scalar_one()
    assert claims == {"groups": ["coaches"], "name": "Zoë"}


def test_expired_or_other_audience_assertions_are_refused(
    db_session: Session, issuer_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = time.time()
    monkeypatch.setattr("backend.core.auth.db_assertions.time.time", lambda: now - 60)
    _refused(db_session, issuer_user, *_receipt(issuer_user))
    monkeypatch.setattr("backend.core.auth.db_assertions.time.time", lambda: now)
    payload, signature = sign_auth_assertion(
        "lodge-db:admin-access", {"actor": str(issuer_user.id)}
    )
    _refused(db_session, issuer_user, payload, signature)


def test_a_verified_assertion_cannot_be_used_as_another_principal_or_issuer(
    db_session: Session, issuer_user: User
) -> None:
    payload, signature = _receipt(issuer_user)
    other = User(id=uuid.uuid4(), email="other@example.test", display_name="Other")
    other.tenant_id = issuer_user.tenant_id
    _refused(db_session, other, payload, signature)
    _refused(db_session, issuer_user, *_receipt(issuer_user, issuer="https://other.example.test"))
    other.tenant_id = uuid.uuid4()
    _refused(db_session, other, payload, signature)


def test_pgcrypto_hmac_matches_the_standard_known_answer(db_session: Session) -> None:
    # RFC 4231 test case 1. This also pins the SQL call's input encoding/order.
    actual = db_session.execute(
        text(
            "SELECT encode(hmac(convert_to('Hi There', 'UTF8'), "
            "decode(repeat('0b',20), 'hex'), 'sha256'), 'hex')"
        )
    ).scalar_one()
    assert actual == "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7"


def test_owner_key_rotation_rejects_old_assertions_and_accepts_new_ones(
    db_session: Session, issuer_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.config import settings
    from backend.core.db.auth_assertions import provision_auth_assertion_key

    payload, signature = _receipt(issuer_user)
    monkeypatch.setattr(
        settings, "auth_signing_key", "rotated-auth-test-key-with-at-least-32-bytes"
    )
    with owner_role(db_session):
        provision_auth_assertion_key(db_session.connection())
    _refused(db_session, issuer_user, payload, signature)
    _submit(db_session, issuer_user, *_receipt(issuer_user))
