"""Read-only embed token service.

Issues capability tokens that an admin pastes into an external
publication / iframe / website so a curated asset is publicly
readable without authentication. The redeem path is the only
public surface — no auth, no cookies, no per-user identity.

Threat model:

  - Plaintext is shown ONCE at issue time. The DB stores only
    the SHA-256 hex digest. A read of ``asset_embed_tokens``
    cannot recover any token plaintext.
  - Token strings start with ``"exemb_"`` so accidental log /
    grep usage shows the prefix and the operator can revoke.
  - Token body is 24 random bytes (``secrets.token_hex``) =
    192 bits of entropy. Brute force at 1B reqs/sec would
    take ~10^49 years on average to hit a single bound token.
  - Verify uses :func:`hmac.compare_digest` against the stored
    hash to defeat timing oracles.
  - Embeddable kinds are gated by an explicit allowlist
    (:data:`EMBEDDABLE_KINDS`) so an admin can't accidentally
    issue an embed for an asset kind that isn't safe to surface
    publicly (for example, an internal operational workspace).
    Today only ``published_dataset`` is embeddable; future
    additions ship case-by-case.
  - Expiry + max-views + manual revoke are all checked on every
    redeem; ``view_count`` is monotonic.
  - Revoke is non-idempotent: a second revoke returns the same
    typed error so the endpoint can't be a token-existence
    oracle (unknown vs revoked map to identical responses).
"""

from __future__ import annotations

import hmac
import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Optional
from urllib.parse import urlparse

from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.security.tokens import generate_plaintext, hash_token
from backend.core.utils.datetime import to_aware_utc, utc_now
from backend.models.assets.embed_tokens import AssetEmbedToken
from backend.models.publishing import PublishedDataset
from backend.modules.assets.registry import AssetKind, model_for
from backend.modules.compliance.policy import (
    PublicReleaseForbiddenError,
    assert_asset_publicly_releasable,
)
from backend.modules.embeds.release import ReleaseRefused, assert_embed_release
from backend.modules.tokens import bump_view_count_atomically

logger = logging.getLogger(__name__)


EMBED_TOKEN_PREFIX = "exemb_"
EMBED_CONTENT_MODES: frozenset[str] = frozenset({"snapshot", "interactive_network"})
_RANDOM_BYTES = 24  # 192 bits of CSPRNG entropy
_EXPECTED_PLAINTEXT_LENGTH = len(EMBED_TOKEN_PREFIX) + (_RANDOM_BYTES * 2)
_MAX_PLAINTEXT_LENGTH = 256  # auth-side cap against amplification

# Asset kinds safe to surface publicly via an embed token. Today
# only published datasets — they're already a curated, citation-
# ready surface. Other kinds (raw documents, network mappings)
# leak too much when surfaced
# without auth and need per-kind review before opt-in.
EMBEDDABLE_KINDS: frozenset[str] = frozenset({AssetKind.PUBLISHED_DATASET.value})


class InvalidEmbedTokenError(ValueError):
    """Raised when issue-time validation fails: bad asset_kind,
    missing asset, etc. Endpoint maps to 422."""


class EmbedRedeemError(LookupError):
    """Raised when a redeem fails for any reason — token unknown,
    expired, revoked, view-cap reached, asset deleted, hash
    mismatch. Distinct from :class:`InvalidEmbedTokenError` so
    the endpoint can map redeem failures to a SINGLE 404 (anti-
    enumeration: every cause produces the same response)."""


@dataclass(frozen=True)
class IssuedEmbedToken:
    """Result of :func:`issue_embed_token`. Plaintext is visible
    here exactly once; subsequent reads of the DB row return
    only the hash."""

    id: uuid.UUID
    plaintext: str
    asset_kind: str
    asset_id: uuid.UUID
    content_mode: str
    promotion_label: Optional[str]
    promotion_url: Optional[str]
    expires_at: Optional[datetime]
    max_views: Optional[int]
    created_at: datetime


def _generate_plaintext() -> str:
    """CSPRNG-backed token plaintext with the stable prefix.
    Delegates to :func:`backend.core.security.tokens.generate_plaintext`
    so api keys and embed tokens share the
    same generation primitive."""
    return generate_plaintext(prefix=EMBED_TOKEN_PREFIX, random_bytes=_RANDOM_BYTES)


def _hash_token(plaintext: str) -> str:
    """SHA-256 hex digest. Stored in DB; comparisons use
    :func:`hmac.compare_digest` to avoid timing oracles.
    Delegates to :func:`backend.core.security.tokens.hash_token`."""
    return hash_token(plaintext)


def issue_embed_token(
    session: Session,
    *,
    asset_kind: str,
    asset_id: uuid.UUID,
    expires_at: Optional[datetime] = None,
    max_views: Optional[int] = None,
    content_mode: str = "snapshot",
    promotion_label: Optional[str] = None,
    promotion_url: Optional[str] = None,
    created_by: Optional[uuid.UUID] = None,
    tenant_id: Optional[uuid.UUID] = None,
) -> IssuedEmbedToken:
    """Mint a new embed token. Plaintext returned exactly once
    in the result; subsequent reads of the row return only the
    SHA-256 hash.

    Validates that ``asset_kind`` is in :data:`EMBEDDABLE_KINDS`
    AND that the asset row exists at issue time (so an admin
    can't issue a token bound to a deleted / typo'd id and have
    it 404 silently at every redeem)."""
    if asset_kind not in EMBEDDABLE_KINDS:
        raise InvalidEmbedTokenError(
            f"asset_kind {asset_kind!r} is not embeddable; allowed: {sorted(EMBEDDABLE_KINDS)}"
        )
    if content_mode not in EMBED_CONTENT_MODES:
        raise InvalidEmbedTokenError(
            f"content_mode {content_mode!r} is invalid; allowed: {sorted(EMBED_CONTENT_MODES)}"
        )
    if max_views is not None and max_views < 1:
        raise InvalidEmbedTokenError("max_views must be >= 1 or None")
    if content_mode == "interactive_network" and max_views is not None:
        raise InvalidEmbedTokenError(
            "interactive_network tokens cannot use max_views; use expiry and revocation"
        )
    if expires_at is not None and expires_at <= utc_now():
        raise InvalidEmbedTokenError("expires_at must be in the future")
    promotion_label, promotion_url = _validate_promotion(
        promotion_label,
        promotion_url,
    )
    # Confirm the asset row exists. This is a service-layer
    # integrity check — there's no FK on (asset_kind, asset_id)
    # because the asset_id targets one of N kind-specific tables.
    model = model_for(asset_kind)
    asset = session.get(model, asset_id)
    if asset is None:
        raise InvalidEmbedTokenError(f"asset {asset_kind}:{asset_id} not found")
    asset_tenant_id = getattr(asset, "tenant_id", None)
    if tenant_id is not None and asset_tenant_id is not None and asset_tenant_id != tenant_id:
        # Preserve the same missing-asset shape for a cross-tenant probe.
        raise InvalidEmbedTokenError(f"asset {asset_kind}:{asset_id} not found")
    if content_mode == "interactive_network":
        _validate_interactive_network_publication(asset)
    token_id = uuid.uuid4()
    _require_public_release(
        session,
        asset,
        token_id=token_id,
        content_mode=content_mode,
    )
    project_id = getattr(asset, "project_id", None)
    # Issue-time policy gate: refuse to mint a public-iframe
    # token for an asset whose project is FERPA-protected or carries
    # an export-control classification. Defense-in-depth — redeem
    # path also re-checks so a flag flipped after issuance still
    # shields the asset.
    try:
        assert_asset_publicly_releasable(session, asset_kind, asset_id)
    except PublicReleaseForbiddenError as exc:
        raise InvalidEmbedTokenError(str(exc)) from exc
    plaintext = _generate_plaintext()
    token_hash = _hash_token(plaintext)
    row = AssetEmbedToken(
        id=token_id,
        tenant_id=tenant_id,
        project_id=project_id,
        asset_kind=asset_kind,
        asset_id=asset_id,
        content_mode=content_mode,
        promotion_label=promotion_label,
        promotion_url=promotion_url,
        token_hash=token_hash,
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
        # CSPRNG hash collision is astronomically unlikely
        # (SHA-256 over 192 bits of entropy), but the unique
        # gate also defends against a buggy CSPRNG. Surface as
        # InvalidEmbedTokenError so the caller retries.
        session.rollback()
        raise InvalidEmbedTokenError("token hash collision; retry")
    return IssuedEmbedToken(
        id=row.id,
        plaintext=plaintext,
        asset_kind=asset_kind,
        asset_id=asset_id,
        content_mode=content_mode,
        promotion_label=promotion_label,
        promotion_url=promotion_url,
        expires_at=expires_at,
        max_views=max_views,
        created_at=row.created_at,
    )


def _require_public_release(
    session: Session,
    asset: object,
    *,
    token_id: uuid.UUID,
    content_mode: str,
) -> None:
    """Refuse a token whose anonymous reader could not be served the publication.

    Evaluated as the token's own guest reader, exactly as every redeem is, in
    the publication's own tenant (the release check resolves it when no tenant
    is in scope). Whether the token's tenant matches is the caller's check.
    """
    if not isinstance(asset, PublishedDataset):
        raise InvalidEmbedTokenError("only published datasets are embeddable")
    with (
        principal_scope(
            AccessPrincipal("guest", f"embed:{token_id}", viewer_project_id=asset.project_id)
        ),
        tenant_scope(None),
    ):
        try:
            assert_embed_release(session, asset, content_mode=content_mode)
        except ReleaseRefused as exc:
            raise InvalidEmbedTokenError(
                "This publication holds content that is not released for public embedding"
            ) from exc


def _validate_promotion(
    label: Optional[str],
    url: Optional[str],
) -> tuple[Optional[str], Optional[str]]:
    clean_label = label.strip() if label else None
    clean_url = url.strip() if url else None
    if (clean_label is None) != (clean_url is None):
        raise InvalidEmbedTokenError("promotion_label and promotion_url must be provided together")
    if clean_label is None or clean_url is None:
        return None, None
    if len(clean_label) > 80 or len(clean_url) > 2048:
        raise InvalidEmbedTokenError("promotion link is too long")
    parsed = urlparse(clean_url)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
        raise InvalidEmbedTokenError(
            "promotion_url must be an HTTPS URL without embedded credentials"
        )
    return clean_label, clean_url


def _validate_interactive_network_publication(asset: object) -> None:
    """Limit interactive capability to curated ontology-network publications."""

    if not isinstance(asset, PublishedDataset):
        raise InvalidEmbedTokenError("interactive_network is only available for published datasets")
    payload = asset.payload if isinstance(asset.payload, dict) else {}
    if (
        asset.source_type != "network"
        or payload.get("source_kind") != "entities"
        or asset.source_id is None
    ):
        raise InvalidEmbedTokenError("interactive_network requires an entity-network publication")


def verify_embed_token(
    session: Session,
    *,
    plaintext: str,
) -> AssetEmbedToken:
    """Resolve a plaintext token to its row, verifying the hash
    in constant time. Does NOT increment view_count, does NOT
    check expiry/cap/revocation — :func:`redeem_embed_token`
    layers those on top.

    Raises :class:`EmbedRedeemError` for any failure (unknown,
    bad shape, length-cap exceeded). The endpoint maps a single
    404 across every cause so this isn't a token-existence
    oracle.
    """
    if not isinstance(plaintext, str) or not plaintext:
        raise EmbedRedeemError("token missing")
    if len(plaintext) > _MAX_PLAINTEXT_LENGTH:
        # Reject obviously-pathological input before paying the
        # SHA-256 cost. A real token is exactly
        # _EXPECTED_PLAINTEXT_LENGTH chars.
        raise EmbedRedeemError("token too long")
    if not plaintext.startswith(EMBED_TOKEN_PREFIX):
        # Wrong namespace — could be a personal API key
        # (``exk_…``) pasted into the embed slot. Same generic
        # error so the response isn't a key-namespace oracle.
        raise EmbedRedeemError("token shape invalid")
    candidate_hash = _hash_token(plaintext)
    row = session.scalar(
        select(AssetEmbedToken).where(col(AssetEmbedToken.token_hash) == candidate_hash)
    )
    if row is None:
        raise EmbedRedeemError("token not found")
    # Defense-in-depth: even though the SELECT was an exact-
    # equality on the unique hash column, the comparison still
    # goes through hmac.compare_digest. Wider lookup shapes
    # such as prefix scans must preserve the same
    # constant-time invariant.
    if not hmac.compare_digest(row.token_hash, candidate_hash):
        raise EmbedRedeemError("token mismatch")
    return row


def redeem_embed_token(
    session: Session,
    *,
    plaintext: str,
) -> AssetEmbedToken:
    """Verify + check expiry/cap/revocation + bump view_count.
    Returns the validated row. Caller renders the asset from
    ``row.asset_kind`` + ``row.asset_id``.

    Every failure path raises :class:`EmbedRedeemError` with
    the SAME error class; the endpoint maps to 404. This is the
    anti-enumeration guarantee — an external visitor can't
    distinguish "token unknown" from "token expired" from
    "view cap exceeded".
    """
    with embed_reader_scope(session, plaintext=plaintext, consume=True) as row:
        return row


@contextmanager
def embed_reader_scope(
    session: Session, *, plaintext: str, consume: bool = False
) -> Iterator[AssetEmbedToken]:
    """Only a verified capability may establish this public reader identity."""
    row = verify_embed_token(session, plaintext=plaintext)
    if row.project_id is None:
        # A token with no recorded project has no project to read: it reads nothing.
        raise EmbedRedeemError("token has no project")
    with (
        principal_scope(
            AccessPrincipal("guest", f"embed:{row.id}", viewer_project_id=row.project_id)
        ),
        tenant_scope(row.tenant_id),
    ):
        _assert_embed_token_active(session, row)
        if consume:
            _consume_embed_view(session, row)
        yield row


def _consume_embed_view(session: Session, row: AssetEmbedToken) -> None:
    # Race-free atomic conditional UPDATE — see
    # :mod:`backend.modules.tokens.atomic_view_cap` for why
    # the SELECT-then-UPDATE shape was wrong (a security pass
    # caught the unbounded overshoot). Centralised so a future
    # fix to the cap-enforcement SQL lands here AND in
    # the share-links service in lockstep.
    bumped = bump_view_count_atomically(
        session,
        model=AssetEmbedToken,
        row_id=row.id,
        max_views=row.max_views,
    )
    if not bumped:
        raise EmbedRedeemError("token view cap exceeded")
    session.refresh(row)


def validate_embed_token(
    session: Session,
    *,
    plaintext: str,
) -> AssetEmbedToken:
    """Verify + check expiry/cap/revocation without bumping views."""
    with embed_reader_scope(session, plaintext=plaintext) as row:
        return row


def _assert_embed_token_active(
    session: Session,
    row: AssetEmbedToken,
) -> None:
    now = utc_now()
    if row.revoked_at is not None:
        raise EmbedRedeemError("token revoked")
    if row.expires_at is not None and to_aware_utc(row.expires_at) <= now:
        raise EmbedRedeemError("token expired")
    if row.max_views is not None and row.view_count >= row.max_views:
        raise EmbedRedeemError("token view cap exceeded")
    # Redeem-time policy gate: a previously-issued token
    # must NOT honour a project that has since been FERPA-flagged
    # or export-classified. Same opaque 404-mapping shape as
    # token-level failures — the response isn't a policy-state
    # oracle.
    try:
        assert_asset_publicly_releasable(session, row.asset_kind, row.asset_id)
    except PublicReleaseForbiddenError as exc:
        raise EmbedRedeemError(f"token blocked by policy: {exc.reason}") from exc
    # Release rules are rechecked on every use, before a view is consumed, so a
    # restriction added after issuance withholds the content. A publication the
    # guest cannot read is answered by the payload hydration's own 404.
    publication = session.get(PublishedDataset, row.asset_id)
    if publication is not None:
        try:
            assert_embed_release(session, publication, content_mode=row.content_mode)
        except ReleaseRefused as exc:
            raise EmbedRedeemError("token blocked by release rules") from exc


def list_embed_tokens(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    asset_kind: Optional[str] = None,
    asset_id: Optional[uuid.UUID] = None,
    include_revoked: bool = False,
    include_expired: bool = False,
    now: Optional[datetime] = None,
) -> list[AssetEmbedToken]:
    """Return embed tokens scoped to ``tenant_id``, ordered
    newest-first.

    Compliance audit surface: when an asset is reclassified or an
    operator wants to know "what embeds currently grant public
    read access," this is where they look. Mirrors the
    share-link listing endpoint shape so a future generalised
    "capability tokens admin" surface can hydrate from both
    sources without bespoke shape per kind.

    Filters:
      - ``asset_kind`` / ``asset_id``: optional narrowing. Pass
        ``asset_kind`` alone to see all embeds for a kind, or both
        to see embeds for one specific asset.
      - ``include_revoked``: defaults False — revoked rows hidden
        unless the operator explicitly opts in. The row stays in
        the table for audit either way.
      - ``include_expired``: defaults False — same rationale.
        ``expires_at`` in the past with this flag off hides the
        row from the listing without removing it.

    Tenant scope is strict equality (including both being None —
    matches the rest of the embeds module's posture). The caller
    is responsible for enforcing that the actor is allowed to see
    this tenant's tokens — endpoints route through
    ``require_admin`` + ``require_tenant_context``.

    Caller MUST verify admin access BEFORE calling this — the
    service trusts the gate happened at the endpoint."""
    current = now or utc_now()
    stmt = select(AssetEmbedToken).where(
        AssetEmbedToken.tenant_id == tenant_id
        if tenant_id is not None
        else col(AssetEmbedToken.tenant_id).is_(None)
    )
    if asset_kind is not None:
        stmt = stmt.where(AssetEmbedToken.asset_kind == asset_kind)
    if asset_id is not None:
        stmt = stmt.where(AssetEmbedToken.asset_id == asset_id)
    if not include_revoked:
        stmt = stmt.where(col(AssetEmbedToken.revoked_at).is_(None))
    if not include_expired:
        # ``expires_at IS NULL`` (never expires) OR
        # ``expires_at > now()`` (still valid).
        stmt = stmt.where(
            or_(
                col(AssetEmbedToken.expires_at).is_(None),
                AssetEmbedToken.expires_at > current,
            )
        )
    stmt = stmt.order_by(AssetEmbedToken.created_at.desc())
    return list(session.scalars(stmt).all())


def revoke_embed_token(
    session: Session,
    *,
    token_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
) -> bool:
    """Revoke a token. Returns True if revoked, False if the row
    is missing OR owned by a different tenant (cross-tenant
    probe → silently false; endpoint maps both to 404).

    Idempotent — re-revoking an already-revoked token is a
    no-op + returns True so an admin retry doesn't surface a
    confusing 'already revoked' error.

    Tenant matching: ``tenant_id`` and ``row.tenant_id`` MUST
    be equal (including both being None — service-layer test
    callers pass None and write rows without tenant scope).
    A non-None caller probing a None-tenant row (or vice
    versa) returns False — same anti-enumeration response as a
    cross-tenant probe. This closes a tenant-scoping footgun where a
    non-tenant-scoped row would be revokable by every tenant.
    """
    row = session.get(AssetEmbedToken, token_id)
    if row is None or row.tenant_id != tenant_id:
        return False
    if row.revoked_at is None:
        row.revoked_at = utc_now()
        session.add(row)
        session.flush()
    return True
