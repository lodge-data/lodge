"""Read-only embed-token endpoints.

POST   /api/embeds                  (admin)
       Issues an embed token for an asset. Plaintext returned
       exactly once in the response.

DELETE /api/embeds/{token_id}       (admin)
       Revokes an issued token. Anti-enumeration 404 for cross-
       tenant probes.

GET    /api/embeds/{token}          (UNAUTH)
       Public redeem endpoint. Validates the token + bumps
       view_count + returns the embed-safe asset payload.
       Single 404 across every failure (unknown / expired /
       revoked / view-cap-reached / asset-deleted).
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import (
    get_session,
    parse_actor,
    require_tenant_context,
    verify_asset_capability,
)
from backend.api.embeds.public_graph import router as public_graph_router
from backend.api.embeds.public_graph_analysis import router as public_analysis_router
from backend.api.embeds.public_payloads import build_embed_payload
from backend.api.embeds.telemetry import admin_router as telemetry_admin_router
from backend.api.embeds.telemetry import public_router as telemetry_public_router
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.modules.assets.types import AssetKind
from backend.modules.embeds import (
    EMBEDDABLE_KINDS,
    EmbedRedeemError,
    InvalidEmbedTokenError,
    embed_reader_scope,
    issue_embed_token,
    list_embed_tokens,
    revoke_embed_token,
)
from backend.modules.permissions.data_access.operation_gate import (
    OperationRefused,
    require_operation,
)

logger = logging.getLogger(__name__)


admin_router = APIRouter(prefix="/embeds", tags=["embeds"])
public_router = APIRouter(prefix="/embeds", tags=["embeds"])
admin_router.include_router(telemetry_admin_router)
public_router.include_router(public_graph_router)
public_router.include_router(public_analysis_router)
public_router.include_router(telemetry_public_router)


class EmbedIssueRequest(BaseModel):
    asset_kind: str = Field(min_length=1, max_length=64)
    asset_id: uuid.UUID
    content_mode: str = Field(default="snapshot", max_length=32)
    expires_at: Optional[datetime] = None
    max_views: Optional[int] = Field(default=None, ge=1, le=1_000_000)
    promotion_label: Optional[str] = Field(default=None, max_length=80)
    promotion_url: Optional[str] = Field(default=None, max_length=2048)


class EmbedIssueResponse(BaseModel):
    """One-time response. ``plaintext`` is the capability secret
    — show it to the operator and let them paste it into their
    embed URL. The server stores only the SHA-256 hash; this
    plaintext is NEVER recoverable from the DB."""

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


class EmbedRedeemResponse(BaseModel):
    """Embed-safe asset payload. Today only ``published_dataset``
    is embeddable; the response carries the kind-specific subset
    that's safe to render in an iframe with no auth context.

    Public-safe fields for ``published_dataset``:
      - ``label`` (operator-set title)
      - ``description`` (operator-set blurb)
      - ``source_name_at_publish`` (origin display)
      - ``citation_metadata`` (DOI, authors — already designed
        to be public)
      - ``source_type`` (network / document_workspace / spreadsheet /
        transform — frontend uses this to
        pick the right content renderer)
      - ``payload`` (the publication's frozen snapshot — the
        content the embed actually displays. The publish adapters
        produce this as a self-contained network, document,
        spreadsheet, or transform snapshot. It contains no internal IDs
        like tenant_id/project_id/published_by — those live on
        the PublishedDataset row, not in the snapshot)

    ``branding`` carries the asset's tenant brand surface
    (display name, logo URL, primary/accent colors, default locale)
    so the embed renders in the customer's brand without a
    follow-up authenticated round trip. Locale flows into
    ``<html lang>`` + date/number formatting on the page.

    Internal fields like ``project_id``, ``published_by``,
    ``visibility``, ``tenant_id``, AND ``asset_id`` (internal UUID)
    are NEVER surfaced — an external visitor with the embed token
    must not be able to correlate publications or probe other
    endpoints using the internal identifier."""

    asset_kind: str
    content_mode: str = "snapshot"
    label: str
    description: Optional[str]
    source_name_at_publish: Optional[str]
    source_type: Optional[str] = None
    citation_metadata: Optional[dict]
    payload: Optional[dict] = None
    expires_at: Optional[datetime]
    branding: Optional[dict] = None
    promotion: Optional[dict[str, str]] = None


def _require_issuer_reads_asset(
    session: Any, asset_kind: str, asset_id: uuid.UUID, user: AuthUser
) -> None:
    """An embed publishes the asset to anyone holding the token, so the issuer
    must be able to read it. ``tenant.integration.manage`` is grantable without
    any project access; without this a holder could publish a project they
    cannot open. A missing asset falls through to the service's own check."""
    from backend.modules.assets import model_for

    asset = session.get(model_for(asset_kind), asset_id)
    if asset is None or getattr(asset, "project_id", None) is None:
        return
    verify_asset_capability(
        session,
        project_id=asset.project_id,
        asset_kind=asset_kind,
        asset_id=asset_id,
        user=user,
        required_capability="asset.read.content",
        detail=f"asset {asset_kind}:{asset_id} not found",
    )
    # An embed releases the asset outside Lodge, which its ``embed`` rules
    # govern for the issuer too; the service then evaluates the same rules
    # for the token's anonymous reader.
    try:
        require_operation(
            session, asset.project_id, AssetKind(asset_kind), asset_id, "embed", properties=None
        )
    except OperationRefused as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This asset is not released for embedding",
        ) from exc


@admin_router.post(
    "",
    response_model=EmbedIssueResponse,
    status_code=status.HTTP_201_CREATED,
)
def issue_embed(
    body: EmbedIssueRequest,
    user: AuthUser = Depends(require_tenant_capability("tenant.integration.manage")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> EmbedIssueResponse:
    """Issue a new embed token for an asset. The plaintext in
    the response is shown once — the operator captures it and
    pastes it into their iframe URL."""
    if body.asset_kind not in EMBEDDABLE_KINDS:
        # Reject early at the API boundary too, with a friendlier
        # message; the service layer would also catch this.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"asset_kind {body.asset_kind!r} is not embeddable; "
                f"allowed: {sorted(EMBEDDABLE_KINDS)}"
            ),
        )
    actor_id = parse_actor(user)
    with get_session() as session:
        _require_issuer_reads_asset(session, body.asset_kind, body.asset_id, user)
        try:
            issued = issue_embed_token(
                session,
                asset_kind=body.asset_kind,
                asset_id=body.asset_id,
                expires_at=body.expires_at,
                max_views=body.max_views,
                content_mode=body.content_mode,
                promotion_label=body.promotion_label,
                promotion_url=body.promotion_url,
                created_by=actor_id,
                tenant_id=tenant_id,
            )
        except InvalidEmbedTokenError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        session.commit()
        return EmbedIssueResponse(
            id=issued.id,
            plaintext=issued.plaintext,
            asset_kind=issued.asset_kind,
            asset_id=issued.asset_id,
            content_mode=issued.content_mode,
            promotion_label=issued.promotion_label,
            promotion_url=issued.promotion_url,
            expires_at=issued.expires_at,
            max_views=issued.max_views,
            created_at=issued.created_at,
        )


class EmbedTokenListEntry(BaseModel):
    """One row in the admin listing.

    Strict whitelist construction: ``token_hash`` is NEVER
    surfaced. The plaintext was displayed-once at issue time;
    operators rotate by issuing a new token and revoking the old.
    """

    id: uuid.UUID
    asset_kind: str
    asset_id: uuid.UUID
    content_mode: str
    expires_at: Optional[datetime]
    max_views: Optional[int]
    view_count: int
    revoked_at: Optional[datetime]
    created_at: datetime
    created_by: Optional[uuid.UUID]


@admin_router.get("", response_model=list[EmbedTokenListEntry])
def list_embeds(
    asset_kind: Optional[str] = Query(default=None, max_length=64),
    asset_id: Optional[uuid.UUID] = Query(default=None),
    include_revoked: bool = Query(default=False),
    include_expired: bool = Query(default=False),
    _user: AuthUser = Depends(require_tenant_capability("tenant.integration.manage")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> list[EmbedTokenListEntry]:
    """List embed tokens for the caller's tenant.

    Compliance-audit surface — when an asset is reclassified or
    an operator wants to know "what embeds currently grant
    public read access," this is the answer.

    Defaults exclude revoked + expired rows. Pass
    ``?include_revoked=true`` / ``?include_expired=true`` to
    widen the view; the rows stay in the table for audit either
    way.

    Whitelist response shape — ``token_hash`` NEVER appears.
    The plaintext was displayed-once at issue time; operators
    rotate by issuing a new token and revoking the old.

    Tenant scope is enforced by ``require_tenant_context`` — a
    cross-tenant probe gets the empty list (the rows aren't
    visible to a different tenant's admin)."""
    if asset_kind is not None and asset_kind not in EMBEDDABLE_KINDS:
        # Match the issue endpoint's 422 surface for unknown
        # kinds. An admin filtering by an asset_kind that can't
        # have embeds is a caller bug — fail loud rather than
        # silently returning [].
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"asset_kind {asset_kind!r} is not embeddable; allowed: {sorted(EMBEDDABLE_KINDS)}"
            ),
        )
    with get_session() as session:
        rows = list_embed_tokens(
            session,
            tenant_id=tenant_id,
            asset_kind=asset_kind,
            asset_id=asset_id,
            include_revoked=include_revoked,
            include_expired=include_expired,
        )
    return [
        EmbedTokenListEntry(
            id=row.id,
            asset_kind=row.asset_kind,
            asset_id=row.asset_id,
            content_mode=row.content_mode,
            expires_at=row.expires_at,
            max_views=row.max_views,
            view_count=row.view_count,
            revoked_at=row.revoked_at,
            created_at=row.created_at,
            created_by=row.created_by,
        )
        for row in rows
    ]


@admin_router.delete(
    "/{token_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
def revoke_embed(
    token_id: uuid.UUID,
    _user: AuthUser = Depends(require_tenant_capability("tenant.integration.manage")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> Response:
    with get_session() as session:
        ok = revoke_embed_token(session, token_id=token_id, tenant_id=tenant_id)
        if not ok:
            # Anti-enumeration: same 404 for missing-row and
            # cross-tenant probe.
            raise HTTPException(status_code=404, detail="token not found")
        session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@public_router.get("/{token}")
def redeem_embed(token: str) -> JSONResponse:
    """Public, unauth redeem. Single 404 across every failure
    path so the endpoint isn't a token-existence oracle.

    Sets ``Access-Control-Allow-Origin: *`` so the embed page can
    call this endpoint from inside a cross-origin iframe. Only the
    public router carries this header — the admin routes that use
    session cookies must never be CORS-open."""
    # Token prefix is the namespace tag (``exemb_``) plus the first
    # 8 hex chars of the random body. Enough to correlate brute-
    # force patterns across audit rows without leaking enough to
    # bypass the SHA-256 hash gate. Matches the share-link pattern.
    token_prefix = token[:13] + "..." if len(token) > 13 else token
    with get_session() as session:
        try:
            with embed_reader_scope(session, plaintext=token, consume=True) as row:
                # Hydrate the embed-safe payload.
                try:
                    payload = build_embed_payload(
                        session, row.asset_kind, row.asset_id, content_mode=row.content_mode
                    )
                except Exception as exc:
                    # Asset deleted between issue and redeem, or kind
                    # registry drift. Same generic 404.
                    logger.warning("embed redeem hydrate failed: %s", exc)
                    record_event(
                        session=session,
                        event_type="embed.redeem_failed",
                        outcome="failure",
                        target_type=row.asset_kind,
                        target_id=str(row.asset_id),
                        details={
                            "token_prefix": token_prefix,
                            "embed_token_id": str(row.id),
                            "reason": "hydrate_failed",
                        },
                    )
                    session.commit()
                    raise HTTPException(status_code=404, detail="embed not found") from exc
                record_event(
                    session=session,
                    event_type="embed.redeemed",
                    outcome="success",
                    target_type=row.asset_kind,
                    target_id=str(row.asset_id),
                    details={
                        "token_prefix": token_prefix,
                        "embed_token_id": str(row.id),
                    },
                )
                session.commit()
                body = EmbedRedeemResponse(
                    asset_kind=row.asset_kind,
                    content_mode=row.content_mode,
                    expires_at=row.expires_at,
                    promotion=(
                        {"label": row.promotion_label, "url": row.promotion_url}
                        if row.promotion_label and row.promotion_url
                        else None
                    ),
                    **payload,
                )
                return JSONResponse(
                    content=body.model_dump(mode="json"),
                    headers={"Access-Control-Allow-Origin": "*"},
                )
        except EmbedRedeemError as exc:
            # Generic error shape — every failure cause
            # collapses to the same response so an external
            # visitor can't distinguish unknown / expired /
            # revoked / view-cap / policy-blocked.
            logger.info("embed redeem rejected: %s", exc)
            record_event(
                session=session,
                event_type="embed.redeem_failed",
                outcome="failure",
                details={
                    "token_prefix": token_prefix,
                    "reason": str(exc)[:64],
                },
            )
            session.commit()
            raise HTTPException(status_code=404, detail="embed not found") from exc


__all__ = ["admin_router", "public_router"]
