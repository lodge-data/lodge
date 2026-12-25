"""Share-link capability tokens.

Issues capability tokens an admin shares with an external
collaborator who isn't on the platform. The redeem path is
unauth — the token IS the access — but supports an optional
bcrypt-hashed password for defence-in-depth.

Threat model is the same as embed tokens, plus password:

  - Plaintext is shown ONCE at issue time. The DB stores only
    the SHA-256 hex digest of the token. A read of
    ``asset_share_links`` cannot recover any token plaintext.
  - Token strings start with ``"exsh_"`` so an operator who
    greps a leaked token can see the namespace and revoke.
  - Token body is 24 random bytes (192 bits CSPRNG). Brute-
    force at 1B reqs/sec would take ~10^49 years.
  - Password (when set) is bcrypt-hashed using the same helper
    the user-auth path uses. ``bcrypt.checkpw`` is the
    constant-time comparison.
  - Verify-token path uses :func:`hmac.compare_digest` against
    the stored token hash to defeat timing oracles.
  - SHAREABLE_KINDS allowlist gates which asset kinds can be
    shared. Today: published_dataset, document, file, datatable —
    the read-only payloads that are safe to render to a one-
    time external collaborator. Other kinds (network mappings,
    raw entities) need per-kind
    review before opt-in.
  - Expiry + max-views + manual revoke checked on every
    redeem; ``view_count`` enforced via atomic conditional
    UPDATE so concurrent redeems can't overshoot the cap.
  - Anti-enumeration: every token failure (unknown / expired /
    revoked / cap-reached) maps to a single 404. Wrong-password
    is the ONE exception — we return 401 so the user can
    retry — at the cost of leaking "the token exists" to a
    caller who already typed a 192-bit secret correctly.
"""

from __future__ import annotations

import hmac
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

import bcrypt
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.core.security.tokens import generate_plaintext, hash_token
from backend.core.utils.datetime import to_aware_utc, utc_now
from backend.models.assets.share_links import AssetShareLink
from backend.modules.assets.registry import AssetKind, model_for
from backend.modules.compliance.policy import (
    PublicReleaseForbiddenError,
    assert_asset_publicly_releasable,
)
from backend.modules.tokens import bump_view_count_atomically

logger = logging.getLogger(__name__)


SHARE_TOKEN_PREFIX = "exsh_"
_RANDOM_BYTES = 24  # 192 bits of CSPRNG entropy
_MAX_PLAINTEXT_LENGTH = 256  # auth-side cap against amplification
_MAX_PASSWORD_LENGTH = 256  # bcrypt practical cap

# Asset kinds safe to share via a one-time external link.
# Broader than the embed tokens' EMBEDDABLE_KINDS — share-links target a
# specific recipient (vs embeds, which are intentionally
# public-once-token-is-out), so document + datatable are
# acceptable scope-with-password. Other kinds (network mappings,
# raw entities) need per-kind
# safety review before opt-in.
SHAREABLE_KINDS: frozenset[str] = frozenset(
    {
        AssetKind.PUBLISHED_DATASET.value,
        AssetKind.DOCUMENT.value,
        AssetKind.FILE.value,
        AssetKind.DATATABLE.value,
    }
)


class InvalidShareLinkError(ValueError):
    """Raised when issue-time validation fails: bad asset_kind,
    missing asset, password too long, etc. Endpoint maps to 422."""


class ShareRedeemError(LookupError):
    """Raised when a redeem fails for any token-level cause —
    unknown / expired / revoked / cap-exceeded / asset-deleted /
    hash mismatch. Single error class so the endpoint can map a
    SINGLE 404 across every cause (anti-enumeration)."""


class ShareWrongPasswordError(PermissionError):
    """Raised when the token is otherwise valid but the supplied
    password is missing or doesn't match the stored hash. Endpoint
    maps to 401 so the caller can retry — distinct from the generic
    404 used for token-level failures.

    Trade-off: returning 401 leaks "the token exists" to a caller
    who already typed a 192-bit secret correctly. That's an
    acceptable leak for the UX of password retry.

    Carries the resolved :class:`AssetShareLink` row so audit hooks
    can record WHICH link was hit — the brute-force signal
    (the operator's primary use case) needs a target_id to group
    attempts per-link.
    """

    def __init__(self, message: str, *, link: "AssetShareLink | None" = None) -> None:
        super().__init__(message)
        self.link = link


@dataclass(frozen=True)
class IssuedShareLink:
    """Result of :func:`issue_share_link`. ``plaintext`` is
    visible here exactly once; subsequent reads of the DB row
    return only the hash."""

    id: uuid.UUID
    plaintext: str
    asset_kind: str
    asset_id: uuid.UUID
    has_password: bool
    expires_at: Optional[datetime]
    max_views: Optional[int]
    created_at: datetime


def _hash_password(plaintext: str) -> str:
    """bcrypt hash of a plaintext password. Same algorithm the
    user-auth path uses — bcrypt's built-in salt + cost factor
    handles the brute-force budget. Returns a UTF-8 string."""
    return bcrypt.hashpw(plaintext.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def _verify_password(plaintext: str, stored_hash: str) -> bool:
    """Constant-time bcrypt comparison. Returns False on any
    parse failure rather than raising."""
    try:
        return bcrypt.checkpw(plaintext.encode("utf-8"), stored_hash.encode("utf-8"))
    except (TypeError, ValueError):
        return False


def issue_share_link(
    session: Session,
    *,
    asset_kind: str,
    asset_id: uuid.UUID,
    password: Optional[str] = None,
    expires_at: Optional[datetime] = None,
    max_views: Optional[int] = None,
    created_by: Optional[uuid.UUID] = None,
    tenant_id: Optional[uuid.UUID] = None,
) -> IssuedShareLink:
    """Mint a new share link. Plaintext token returned exactly
    once; subsequent reads of the row return only the SHA-256
    hash. Optional bcrypt-hashed password.

    Validates that ``asset_kind`` is in :data:`SHAREABLE_KINDS`
    AND that the asset row exists at issue time."""
    if asset_kind not in SHAREABLE_KINDS:
        raise InvalidShareLinkError(
            f"asset_kind {asset_kind!r} is not shareable; allowed: {sorted(SHAREABLE_KINDS)}"
        )
    if max_views is not None and max_views < 1:
        raise InvalidShareLinkError("max_views must be >= 1 or None")
    if expires_at is not None and expires_at <= utc_now():
        raise InvalidShareLinkError("expires_at must be in the future")
    if password is not None:
        if not isinstance(password, str):
            raise InvalidShareLinkError("password must be a string")
        if not password:
            raise InvalidShareLinkError("password must not be empty")
        if len(password.encode("utf-8")) > _MAX_PASSWORD_LENGTH:
            raise InvalidShareLinkError(
                f"password length {len(password)} exceeds {_MAX_PASSWORD_LENGTH} bytes"
            )
    # Confirm the asset row exists. Service-layer integrity
    # check — there's no FK on (asset_kind, asset_id) because
    # the asset_id targets one of N kind-specific tables.
    model = model_for(asset_kind)
    asset = session.get(model, asset_id)
    if asset is None:
        raise InvalidShareLinkError(f"asset {asset_kind}:{asset_id} not found")
    # Issue-time policy gate: refuse to mint a public-access token
    # for an asset whose project is FERPA-protected or carries an
    # export-control classification. Redeem-time also re-checks so
    # a flag flipped after issuance still shields the asset.
    try:
        assert_asset_publicly_releasable(session, asset_kind, asset_id)
    except PublicReleaseForbiddenError as exc:
        raise InvalidShareLinkError(str(exc)) from exc
    plaintext = generate_plaintext(prefix=SHARE_TOKEN_PREFIX, random_bytes=_RANDOM_BYTES)
    token_hash = hash_token(plaintext)
    password_hash = _hash_password(password) if password is not None else None
    row = AssetShareLink(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        asset_kind=asset_kind,
        asset_id=asset_id,
        token_hash=token_hash,
        password_hash=password_hash,
        expires_at=expires_at,
        max_views=max_views,
        view_count=0,
        revoked_at=None,
        created_by=created_by,
    )
    session.add(row)
    try:
        session.flush()
    except IntegrityError:
        # CSPRNG hash collision is astronomically unlikely; the
        # unique gate also defends against a buggy CSPRNG.
        session.rollback()
        raise InvalidShareLinkError("token hash collision; retry")
    return IssuedShareLink(
        id=row.id,
        plaintext=plaintext,
        asset_kind=asset_kind,
        asset_id=asset_id,
        has_password=password_hash is not None,
        expires_at=expires_at,
        max_views=max_views,
        created_at=row.created_at,
    )


def verify_share_link(
    session: Session,
    *,
    plaintext: str,
) -> AssetShareLink:
    """Resolve a plaintext token to its row, verifying the hash
    in constant time. Does NOT check expiry / cap / revocation /
    password — :func:`redeem_share_link` layers those on top.

    Raises :class:`ShareRedeemError` for any token-level
    failure (unknown / bad shape / length-cap exceeded). The
    endpoint maps a single 404 across every cause."""
    if not isinstance(plaintext, str) or not plaintext:
        raise ShareRedeemError("token missing")
    if len(plaintext) > _MAX_PLAINTEXT_LENGTH:
        raise ShareRedeemError("token too long")
    if not plaintext.startswith(SHARE_TOKEN_PREFIX):
        # Wrong namespace — could be an embed token (``exemb_``)
        # or a personal API key (``exk_``). Same generic error
        # so the response isn't a key-namespace oracle.
        raise ShareRedeemError("token shape invalid")
    candidate_hash = hash_token(plaintext)
    row = session.scalar(
        select(AssetShareLink).where(col(AssetShareLink.token_hash) == candidate_hash)
    )
    if row is None:
        raise ShareRedeemError("token not found")
    # Defense-in-depth: even though the SELECT was an exact-
    # equality on the unique hash column, the comparison still
    # goes through hmac.compare_digest. Wider lookup shapes
    # such as prefix scans must preserve the same
    # constant-time invariant.
    if not hmac.compare_digest(row.token_hash, candidate_hash):
        raise ShareRedeemError("token mismatch")
    return row


def redeem_share_link(
    session: Session,
    *,
    plaintext: str,
    password: Optional[str] = None,
) -> AssetShareLink:
    """Verify token + check expiry/cap/revocation + check
    password (if set) + atomically bump view_count.

    Failure mapping:
      - Token-level failure (unknown / expired / revoked /
        cap-exceeded / hash-mismatch) → :class:`ShareRedeemError`
        → endpoint 404 (anti-enumeration)
      - Password required but absent OR wrong →
        :class:`ShareWrongPasswordError` → endpoint 401 (lets
        the user retry)
    """
    row = verify_share_link(session, plaintext=plaintext)
    now = utc_now()
    if row.revoked_at is not None:
        raise ShareRedeemError("token revoked")
    if row.expires_at is not None and to_aware_utc(row.expires_at) <= now:
        raise ShareRedeemError("token expired")
    # Redeem-time policy gate: a previously-issued token must NOT
    # honour a project that has since been FERPA-flagged or
    # export-classified. Refuse with the same opaque 404-mapping
    # shape as token-level failures so the response isn't a
    # policy-state oracle.
    try:
        assert_asset_publicly_releasable(session, row.asset_kind, row.asset_id)
    except PublicReleaseForbiddenError as exc:
        raise ShareRedeemError(f"token blocked by policy: {exc.reason}") from exc
    if row.password_hash is not None:
        # /security: ALWAYS pay the bcrypt cost when the link is
        # password-gated, even on missing / empty input. A short-
        # circuit on falsy password would create a timing oracle:
        # callers sending an empty password get a microsecond 401
        # while wrong-password attempts pay ~100ms. The latency
        # delta would leak "this token has a password" and
        # distinguish empty-string from real wrong-password
        # attempts at the network level. ``""`` is a sentinel
        # that bcrypt rejects for any real hash; the work is
        # constant.
        candidate = password if password else ""
        if not _verify_password(candidate, row.password_hash):
            raise ShareWrongPasswordError("password required or wrong", link=row)
    # Race-free atomic conditional UPDATE — see
    # :mod:`backend.modules.tokens.atomic_view_cap`. Centralised
    # so the security-critical cap-enforcement SQL stays in
    # lockstep with the embed-token redeem.
    bumped = bump_view_count_atomically(
        session,
        model=AssetShareLink,
        row_id=row.id,
        max_views=row.max_views,
    )
    if not bumped:
        raise ShareRedeemError("token view cap exceeded")
    session.refresh(row)
    return row


def list_share_links(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    asset_kind: Optional[str] = None,
    asset_id: Optional[uuid.UUID] = None,
    include_revoked: bool = False,
    include_expired: bool = False,
    now: Optional[datetime] = None,
) -> list[AssetShareLink]:
    """Return share-links scoped to ``tenant_id``, ordered newest-
    first.

    Compliance audit surface: when a project is reclassified or a
    member leaves, the operator needs to see "what links currently
    grant access to this asset/tenant" so they can revoke
    selectively.

    Filters:
      - ``asset_kind`` / ``asset_id``: pass either or both for a
        narrower view (matches the existing redeem endpoint's
        polymorphic shape).
      - ``include_revoked``: defaults False — revoked rows are
        only shown on explicit opt-in. The row stays in the table
        for audit, but the default operator question is "what's
        live."
      - ``include_expired``: defaults False — same rationale.
        ``expires_at`` in the past with this flag off hides the
        row from the listing without removing it.

    Tenant scope is strict equality (including both being None —
    matches the rest of the share-links module's posture). The
    caller is responsible for enforcing that the actor is allowed
    to see this tenant's links — endpoints route through
    ``require_admin`` + ``require_tenant_context``.

    Caller MUST verify admin access BEFORE calling this — the
    service trusts the gate happened at the endpoint."""
    current = now or utc_now()
    stmt = select(AssetShareLink).where(
        AssetShareLink.tenant_id == tenant_id
        if tenant_id is not None
        else col(AssetShareLink.tenant_id).is_(None)
    )
    if asset_kind is not None:
        stmt = stmt.where(AssetShareLink.asset_kind == asset_kind)
    if asset_id is not None:
        stmt = stmt.where(AssetShareLink.asset_id == asset_id)
    if not include_revoked:
        stmt = stmt.where(col(AssetShareLink.revoked_at).is_(None))
    if not include_expired:
        # ``expires_at IS NULL`` (never expires) OR
        # ``expires_at > now()`` (still valid).
        stmt = stmt.where(
            or_(
                col(AssetShareLink.expires_at).is_(None),
                AssetShareLink.expires_at > current,
            )
        )
    stmt = stmt.order_by(AssetShareLink.created_at.desc())
    return list(session.scalars(stmt).all())


def revoke_share_link(
    session: Session,
    *,
    link_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
) -> bool:
    """Revoke a share link. Returns True on success, False if
    the row is missing OR owned by a different tenant (cross-
    tenant probe → silently false; endpoint maps both to 404).

    Tenant matching is strict equality (including both being
    None — service-layer test callers pass None and write rows
    without tenant scope). A non-None caller probing a
    None-tenant row (or vice versa) returns False — the same
    tenant-isolation footgun closure as the embed tokens.

    Idempotent — re-revoking returns True so an admin retry
    doesn't surface a confusing 'already revoked' error."""
    row = session.get(AssetShareLink, link_id)
    if row is None or row.tenant_id != tenant_id:
        return False
    if row.revoked_at is None:
        row.revoked_at = utc_now()
        session.add(row)
        session.flush()
    return True
