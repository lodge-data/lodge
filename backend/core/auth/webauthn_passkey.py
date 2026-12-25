"""WebAuthn (passkey) MFA service for local-auth users.

Wraps the ``webauthn`` library's registration + authentication
ceremony helpers. Users register multiple authenticators (a laptop's
TouchID, a hardware key, a phone) and any one of them satisfies the
second factor at sign-in.

Stateless challenge handling: instead of stashing the challenge bytes
in a session or Redis, we mint a short-lived JWT (60 seconds) that
carries the challenge + user_id + ceremony type. The verify endpoint
decodes the JWT, asserts the ceremony type matches, and re-runs the
webauthn library's verification using the embedded challenge. The
JWT is signed with the same key as the access token, so a forged
challenge is impossible without the secret.

Coexists with K05's TOTP: a user may have both a TOTP credential
and one or more passkeys. The login flow advertises which methods
are available and the frontend lets the user pick.
"""

from __future__ import annotations

import base64
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlmodel import Session, col, select
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers.cose import COSEAlgorithmIdentifier
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    UserVerificationRequirement,
)

import backend.core.auth.tokens as tokens
from backend.models.access.users import User
from backend.models.access.webauthn import WebauthnCredential

logger = logging.getLogger(__name__)


_REGISTRATION_TOKEN_TYPE = "webauthn_register"
_AUTHENTICATION_TOKEN_TYPE = "webauthn_login"
_CHALLENGE_TTL = timedelta(minutes=1)


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def _rp_id_from_origin(origin: str) -> str:
    """Strip the scheme + port from ``origin`` to get the FIDO2 RP id.

    WebAuthn's RP id is the registrable domain — for ``https://app.example.com:443``
    that's ``app.example.com``. For local dev (``http://localhost:5173``) it's
    ``localhost``.
    """
    no_scheme = origin.split("://", 1)[-1]
    return no_scheme.split(":")[0].split("/")[0]


def _rp_origins(origin: str) -> list[str]:
    """Return the list of acceptable origins for verification.

    Most deployments have one origin; multi-origin (e.g., a custom
    tenant domain plus the shared *.lodge.example.com domain) gets a
    follow-on PR.
    """
    return [origin]


def _issue_challenge_jwt(
    *,
    token_type: str,
    user_id: Optional[uuid.UUID],
    challenge: bytes,
    rp_id: str,
    origin: str,
) -> str:
    payload: dict[str, Any] = {
        "type": token_type,
        "token_type": token_type,  # forward-compat with K05's claim shape
        "challenge": _b64url_encode(challenge),
        "rp_id": rp_id,
        "origin": origin,
    }
    if user_id is not None:
        payload["sub"] = str(user_id)
    return tokens.create_auth_token(payload, _CHALLENGE_TTL)


def _decode_challenge_jwt(raw: str, *, expected_type: str) -> Optional[dict[str, Any]]:
    payload = tokens.decode_auth_token(raw)
    if not payload or payload.get("token_type") != expected_type:
        return None
    return payload


def get_credentials_for_user(session: Session, *, user_id: uuid.UUID) -> list[WebauthnCredential]:
    return list(
        session.scalars(
            select(WebauthnCredential)
            .where(col(WebauthnCredential.user_id) == user_id)
            .order_by(col(WebauthnCredential.created_at))
        )
    )


def has_passkey(session: Session, *, user_id: uuid.UUID) -> bool:
    """Used by the login gate: the second-factor challenge fires when
    the user has any passkey OR a confirmed TOTP credential.
    """
    return bool(
        session.scalar(
            select(WebauthnCredential.id).where(col(WebauthnCredential.user_id) == user_id)
        )
    )


def start_registration(
    *,
    user: User,
    rp_name: str,
    origin: str,
    existing_credentials: list[WebauthnCredential],
) -> tuple[dict[str, Any], str]:
    """Build the FIDO2 registration options + a challenge JWT.

    Returns ``(options_json, challenge_token)``. The frontend hands
    ``options_json`` to ``navigator.credentials.create`` and posts the
    response back along with ``challenge_token`` so the verify
    endpoint can re-derive the challenge.
    """
    rp_id = _rp_id_from_origin(origin)
    excluded = [
        PublicKeyCredentialDescriptor(id=_b64url_decode(c.credential_id))
        for c in existing_credentials
    ]
    options = generate_registration_options(
        rp_id=rp_id,
        rp_name=rp_name,
        user_id=str(user.id).encode("utf-8"),
        user_name=user.email,
        user_display_name=user.display_name or user.email,
        exclude_credentials=excluded,
        authenticator_selection=AuthenticatorSelectionCriteria(
            user_verification=UserVerificationRequirement.PREFERRED,
        ),
        supported_pub_key_algs=[
            COSEAlgorithmIdentifier.ECDSA_SHA_256,
            COSEAlgorithmIdentifier.RSASSA_PKCS1_v1_5_SHA_256,
        ],
    )
    challenge_token = _issue_challenge_jwt(
        token_type=_REGISTRATION_TOKEN_TYPE,
        user_id=user.id,
        challenge=options.challenge,
        rp_id=rp_id,
        origin=origin,
    )
    options_json = _options_to_json(options)
    return options_json, challenge_token


def _options_to_json(options: Any) -> dict[str, Any]:
    """Convert the webauthn library's options object to JSON-safe
    dict. The library returns a dataclass-ish object whose bytes
    fields the frontend needs as base64url strings.
    """
    return {
        "rp": {"name": options.rp.name, "id": options.rp.id},
        "user": {
            "id": _b64url_encode(options.user.id),
            "name": options.user.name,
            "displayName": options.user.display_name,
        },
        "challenge": _b64url_encode(options.challenge),
        "pubKeyCredParams": [
            {"type": "public-key", "alg": int(p.alg)} for p in options.pub_key_cred_params
        ],
        "timeout": options.timeout,
        "excludeCredentials": [
            {
                "type": "public-key",
                "id": _b64url_encode(c.id),
                **({"transports": [t.value for t in c.transports]} if c.transports else {}),
            }
            for c in (options.exclude_credentials or [])
        ],
        "authenticatorSelection": (
            {
                "userVerification": options.authenticator_selection.user_verification.value,
                **(
                    {"residentKey": options.authenticator_selection.resident_key.value}
                    if getattr(options.authenticator_selection, "resident_key", None)
                    else {}
                ),
                **(
                    {
                        "authenticatorAttachment": (
                            options.authenticator_selection.authenticator_attachment.value
                        )
                    }
                    if getattr(options.authenticator_selection, "authenticator_attachment", None)
                    else {}
                ),
            }
            if options.authenticator_selection is not None
            else {}
        ),
        "attestation": options.attestation.value if options.attestation else "none",
    }


def _auth_options_to_json(options: Any) -> dict[str, Any]:
    return {
        "challenge": _b64url_encode(options.challenge),
        "timeout": options.timeout,
        "rpId": options.rp_id,
        "userVerification": options.user_verification.value,
        "allowCredentials": [
            {
                "type": "public-key",
                "id": _b64url_encode(c.id),
                **({"transports": [t.value for t in c.transports]} if c.transports else {}),
            }
            for c in (options.allow_credentials or [])
        ],
    }


class ChallengeMismatchError(Exception):
    """Verify-step input doesn't match the issued challenge token."""


def verify_registration(
    session: Session,
    *,
    user: User,
    challenge_token: str,
    response: dict[str, Any],
    friendly_name: str,
) -> WebauthnCredential:
    """Verify the registration response and store the credential.

    Raises :class:`ChallengeMismatchError` when the challenge token
    is invalid/expired or the embedded user_id doesn't match.
    """
    payload = _decode_challenge_jwt(challenge_token, expected_type=_REGISTRATION_TOKEN_TYPE)
    if payload is None:
        raise ChallengeMismatchError(
            "Registration challenge expired or invalid. Restart enrollment."
        )
    sub = payload.get("sub")
    if sub != str(user.id):
        raise ChallengeMismatchError("Registration challenge belongs to a different user.")

    challenge_bytes = _b64url_decode(payload["challenge"])
    rp_id = payload["rp_id"]
    origin = payload["origin"]

    verification = verify_registration_response(
        credential=response,
        expected_challenge=challenge_bytes,
        expected_rp_id=rp_id,
        expected_origin=_rp_origins(origin),
    )

    cred_id_b64 = _b64url_encode(verification.credential_id)
    public_key_b64 = _b64url_encode(verification.credential_public_key)
    aaguid = str(verification.aaguid) if getattr(verification, "aaguid", None) else None

    row = WebauthnCredential(
        id=uuid.uuid4(),
        user_id=user.id,
        credential_id=cred_id_b64,
        public_key=public_key_b64,
        sign_count=verification.sign_count,
        aaguid=aaguid,
        friendly_name=friendly_name.strip()[:128] or "Passkey",
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    logger.info("WebAuthn credential registered for user=%s name=%s", user.id, row.friendly_name)
    return row


def start_authentication(
    session: Session,
    *,
    user_id: uuid.UUID,
    origin: str,
) -> tuple[dict[str, Any], str]:
    """Build the FIDO2 authentication options + a challenge JWT for
    the login MFA gate. Returns the options JSON for the frontend's
    ``navigator.credentials.get`` call and a challenge token to be
    posted back to the verify endpoint.
    """
    rp_id = _rp_id_from_origin(origin)
    credentials = get_credentials_for_user(session, user_id=user_id)
    options = generate_authentication_options(
        rp_id=rp_id,
        allow_credentials=[
            PublicKeyCredentialDescriptor(id=_b64url_decode(c.credential_id)) for c in credentials
        ],
        user_verification=UserVerificationRequirement.PREFERRED,
    )
    challenge_token = _issue_challenge_jwt(
        token_type=_AUTHENTICATION_TOKEN_TYPE,
        user_id=user_id,
        challenge=options.challenge,
        rp_id=rp_id,
        origin=origin,
    )
    return _auth_options_to_json(options), challenge_token


def verify_authentication(
    session: Session,
    *,
    challenge_token: str,
    response: dict[str, Any],
) -> Optional[uuid.UUID]:
    """Verify the assertion response. On success returns the user_id
    the credential belongs to and updates ``sign_count``. Returns
    ``None`` on any failure (callers raise 401).

    The webauthn library raises if the asserted sign_count goes
    backwards (cloned-device detection); we surface that as a generic
    failure so the audit dashboard treats it as a sign-in attempt
    rather than a server error.
    """
    payload = _decode_challenge_jwt(challenge_token, expected_type=_AUTHENTICATION_TOKEN_TYPE)
    if payload is None:
        return None
    challenge_bytes = _b64url_decode(payload["challenge"])
    rp_id = payload["rp_id"]
    origin = payload["origin"]

    raw_id = response.get("rawId") or response.get("id")
    if not raw_id:
        return None
    cred_id_b64 = raw_id if isinstance(raw_id, str) else _b64url_encode(bytes(raw_id))

    cred = session.scalar(
        select(WebauthnCredential).where(col(WebauthnCredential.credential_id) == cred_id_b64)
    )
    if cred is None:
        return None

    expected_user_id = payload.get("sub")
    if expected_user_id and str(cred.user_id) != expected_user_id:
        # Challenge was issued for user A but the assertion came from
        # a credential owned by user B — refuse rather than auth as B.
        return None

    try:
        verification = verify_authentication_response(
            credential=response,
            expected_challenge=challenge_bytes,
            expected_rp_id=rp_id,
            expected_origin=_rp_origins(origin),
            credential_public_key=_b64url_decode(cred.public_key),
            credential_current_sign_count=cred.sign_count,
            require_user_verification=False,
        )
    except Exception as exc:
        logger.info("WebAuthn assertion verification failed: %s", type(exc).__name__)
        return None

    cred.sign_count = verification.new_sign_count
    cred.last_used_at = datetime.now(timezone.utc)
    cred.updated_at = datetime.now(timezone.utc)
    session.add(cred)
    session.commit()
    return cred.user_id


def delete_credential(session: Session, *, user: User, credential_row_id: uuid.UUID) -> bool:
    """Remove a registered passkey. Returns True iff a matching row
    existed and belonged to ``user``.
    """
    cred = session.get(WebauthnCredential, credential_row_id)
    if cred is None or cred.user_id != user.id:
        return False
    session.delete(cred)
    session.commit()
    return True


__all__ = [
    "ChallengeMismatchError",
    "delete_credential",
    "get_credentials_for_user",
    "has_passkey",
    "start_authentication",
    "start_registration",
    "verify_authentication",
    "verify_registration",
]
