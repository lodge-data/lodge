"""The guest an identity-provider sign-in is.

A token the app owner's identity provider signed names a subject in an issuer.
The first time Lodge sees it, a guest is created in the app's tenant. After
that the same ``(issuer, subject)`` is the same guest, whatever else the token
says. Two rules keep an account from taking over another person's guest:

* an email joins a guest only when the token marks it verified, and then only
  to the guest that already holds that mailbox (an invited athlete signing in
  for the first time), never to a guest bound to another subject's identity;
* a mailbox that is not verified is not stored as the guest's address, so it
  can neither collect a Lodge sign-in link nor satisfy a record link.

The complete verified claims are stored privately on the
identity for grant rules, and a changed claim bumps the guest's
``facts_version`` so grants are recomputed.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.models.access.guests import Guest, GuestIdentity
from backend.modules.guests.links import verify_pending_links
from backend.modules.guests.state_guard import guest_state_write
from backend.modules.guests.viewer import (
    AppViewer,
    ConsentRequired,
    GuestSuspended,
    viewer_subject_hash,
)

_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,63}$")
#: A returning guest's sign-in time is written at most this often.
SIGN_IN_WRITE_INTERVAL = timedelta(minutes=5)
#: Registered claims that change with every token the provider mints. No grant
#: rule reads them, so a new token with only these changed is not a new fact.
_PER_TOKEN_CLAIMS = frozenset({"exp", "iat", "nbf", "jti", "auth_time"})


def _lasting_claims(claims: dict[str, Any] | None) -> dict[str, Any]:
    return {key: value for key, value in (claims or {}).items() if key not in _PER_TOKEN_CLAIMS}


class GuestIdentityConflict(ValueError):
    """A mailbox is already bound to a different verified identity."""


def invited_guest(session: Session, *, tenant_id: uuid.UUID | None, email: str) -> Guest | None:
    """The tenant's guest invited at ``email`` who may still sign in, or ``None``.

    A suspended guest and an address never invited are both ``None``, so a
    caller answers them alike.
    """

    return session.exec(
        select(Guest).where(
            col(Guest.tenant_id) == tenant_id
            if tenant_id is not None
            else col(Guest.tenant_id).is_(None),
            col(Guest.email) == email,
            col(Guest.status).in_(("invited", "active")),
        )
    ).first()


def normalized_email(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    email = value.strip().lower()
    return email if len(email) <= 320 and _EMAIL.fullmatch(email) else None


def _display_name(claims: dict[str, Any], email: str | None) -> str:
    for name in ("name", "preferred_username"):
        value = claims.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return email or "Guest"


def _verified_email(token_claims: dict[str, Any]) -> str | None:
    """The token's address, only when the provider vouches for the mailbox."""
    if token_claims.get("email_verified") is not True:
        return None
    return normalized_email(token_claims.get("email"))


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _find(session: Session, tenant_id: uuid.UUID | None, issuer: str, subject: str):
    return session.exec(
        select(GuestIdentity).where(
            col(GuestIdentity.tenant_id) == tenant_id
            if tenant_id is not None
            else col(GuestIdentity.tenant_id).is_(None),
            col(GuestIdentity.issuer) == issuer,
            col(GuestIdentity.subject) == subject,
        )
    ).first()


def _guest_by_email(session: Session, tenant_id: uuid.UUID | None, email: str) -> Guest | None:
    return session.exec(
        select(Guest).where(
            col(Guest.tenant_id) == tenant_id
            if tenant_id is not None
            else col(Guest.tenant_id).is_(None),
            col(Guest.email) == email,
        )
    ).first()


def _create(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    issuer: str,
    subject: str,
    stored_claims: dict[str, Any],
    token_claims: dict[str, Any],
    email: str | None,
    allow_email_link: bool = True,
) -> tuple[Guest, GuestIdentity, bool]:
    """A guest and identity for a first sign-in. The caller handles a lost race."""
    guest = email and allow_email_link and _guest_by_email(session, tenant_id, email)
    created = not guest
    if (
        guest
        and session.exec(
            select(GuestIdentity.id).where(col(GuestIdentity.guest_id) == guest.id)
        ).first()
    ):
        raise GuestIdentityConflict("This guest is already bound to another identity.")
    if not guest:
        guest = Guest(
            tenant_id=tenant_id,
            email=email if allow_email_link else None,
            display_name=_display_name(token_claims, email),
            status="active",
            created_via="identity_provider",
        )
        session.add(guest)
        session.flush()
    identity = GuestIdentity(
        tenant_id=tenant_id,
        guest_id=guest.id,
        issuer=issuer,
        subject=subject,
        claims=stored_claims,
        last_sign_in_at=_now(),
    )
    session.add(identity)
    session.flush()
    return guest, identity, created


@guest_state_write("identity.sign_in")
def guest_for_provider_token(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    issuer: str,
    subject: str,
    stored_claims: dict[str, Any],
    token_claims: dict[str, Any],
    allow_email_link: bool = True,
) -> tuple[Guest, bool]:
    """The guest this verified token is, created on first sight.

    ``stored_claims`` are the complete verified grant-rule inputs. The separate
    ``token_claims`` supplies the verified address and name. The app's viewer
    response exposes only the claims its publication policy allows.
    Also returns whether this sign-in changed what the guest's grants depend
    on: it activated them, or changed their address or claims.
    """

    email = _verified_email(token_claims)
    identity = _find(session, tenant_id, issuer, subject)
    first_sight = identity is None
    if identity is None:
        try:
            with session.begin_nested():
                _created_guest, identity, _created = _create(
                    session,
                    tenant_id=tenant_id,
                    issuer=issuer,
                    subject=subject,
                    stored_claims=stored_claims,
                    token_claims=token_claims,
                    email=email,
                    allow_email_link=allow_email_link,
                )
        except IntegrityError:
            # A concurrent first request created it; use theirs.
            identity = _find(session, tenant_id, issuer, subject)
            if identity is None:
                raise
    guest = session.get(Guest, identity.guest_id)
    assert guest is not None
    if guest.status == "suspended":
        raise GuestSuspended()
    changed = False
    activated = False
    if email and allow_email_link and guest.email is None:
        other = _guest_by_email(session, tenant_id, email)
        if other is not None and other.id != guest.id:
            # Existing provider identity wins; a separate invitation needs an
            # explicit staff link instead of silently merging two principals.
            raise GuestIdentityConflict("The verified mailbox belongs to another guest.")
        guest.email = email
        changed = True
    if _lasting_claims(identity.claims) != _lasting_claims(stored_claims):
        identity.claims = stored_claims
        changed = True
    now = _now()
    if (
        first_sight
        or changed
        or identity.last_sign_in_at is None
        or now - identity.last_sign_in_at > SIGN_IN_WRITE_INTERVAL
    ):
        identity.last_sign_in_at = now
        session.add(identity)
        if guest.status == "invited":
            guest.status = "active"
            activated = True
        if guest.status != "suspended":
            guest.last_sign_in_at = now
        if changed or first_sight:
            guest.facts_version += 1
        session.add(guest)
    if (
        email
        and guest.email == email
        and verify_pending_links(session, guest, identifier=email, method="identity_provider")
    ):
        guest.facts_version += 1
        session.add(guest)
        changed = True
    session.flush()
    return guest, first_sight or changed or activated


def viewer_from_provider_guest(
    session: Session, guest: Guest, *, scope: str, subject: str, claims: dict[str, Any]
) -> AppViewer:
    """The viewer a provider-signed guest is, or the refusal that applies to them."""

    return refuse_or_viewer(
        session, guest, method="identity_provider", scope=scope, subject=subject, claims=claims
    )


def refuse_or_viewer(
    session: Session,
    guest: Guest,
    *,
    method: str,
    scope: str,
    subject: str,
    claims: dict[str, Any],
) -> AppViewer:
    from backend.modules.guests.consent import has_active_consent

    if guest.status == "suspended":
        raise GuestSuspended()
    if guest.is_minor and not has_active_consent(session, guest.id):
        raise ConsentRequired()
    return AppViewer(
        guest_id=guest.id,
        display_name=guest.display_name,
        email=guest.email,
        is_minor=guest.is_minor,
        method=method,  # type: ignore[arg-type]
        subject=subject,
        subject_hash=viewer_subject_hash(scope, subject),
        claims=claims,
    )


__all__ = [
    "guest_for_provider_token",
    "normalized_email",
    "refuse_or_viewer",
    "viewer_from_provider_guest",
]
