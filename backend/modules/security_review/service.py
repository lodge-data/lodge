"""Per-tenant security-review aggregator (M11).

Reads (no writes) every active capability surface and returns
a structured rollup. Active = NULL revoked_at / deactivated_at,
expires_at unset or in the future.

Tenant scoping: pass ``tenant_id=None`` for sysadmin (cross-
tenant view); pass a real tenant_id for tenant-admin scope.
The function does NOT consult the request contextvar — the
caller (admin endpoint) decides scope from the caller's
``AuthUser.tenant_id``, then passes it in.

Per-row item shape: minimal whitelist of fields needed for the
review screen. Secrets, hashes, and encrypted ciphertexts are
NEVER included — the screen displays only "what exists" without
opening a path to exfiltrate the underlying credential.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import or_
from sqlalchemy import select as sa_select
from sqlmodel import Session, col

from backend.models.access.api_keys import ApiKey
from backend.models.access.service_accounts import ServiceAccount
from backend.models.assets.embed_tokens import AssetEmbedToken
from backend.models.assets.share_links import AssetShareLink
from backend.models.audit.destinations import AuditDestination
from backend.models.communications.webhook_subscriptions import WebhookSubscription

logger = logging.getLogger(__name__)


# Hard cap on per-category rows returned. The aggregator is read-
# all-active by default; in pathological tenants with thousands
# of share links the response could be unbounded. The cap keeps
# the screen renderable; an operator who needs the full list can
# query the per-surface admin endpoint.
_MAX_ROWS_PER_CATEGORY = 50


@dataclass(frozen=True)
class CategorySummary:
    """Per-category breakdown.

    ``label`` is the operator-facing key; ``active_count`` is the
    total number of active rows in scope (may exceed ``len(items)``
    when capped). ``items`` is a sample of the most recent active
    rows, capped at ``_MAX_ROWS_PER_CATEGORY``.
    """

    label: str
    active_count: int
    items: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "active_count": self.active_count,
            "items": list(self.items),
            "truncated": self.active_count > len(self.items),
        }


@dataclass(frozen=True)
class SecurityReviewReport:
    """The full per-tenant rollup."""

    tenant_id: Optional[uuid.UUID]
    collected_at: datetime
    categories: list[CategorySummary] = field(default_factory=list)

    @property
    def total_active(self) -> int:
        return sum(c.active_count for c in self.categories)

    def to_dict(self) -> dict[str, Any]:
        return {
            "tenant_id": str(self.tenant_id) if self.tenant_id else None,
            "collected_at": self.collected_at.astimezone(timezone.utc).isoformat(),
            "total_active": self.total_active,
            "categories": [c.to_dict() for c in self.categories],
        }


def _scope_tenant(stmt: Any, model: Any, tenant_id: Optional[uuid.UUID]) -> Any:
    """Apply the tenant scope to a SELECT.

    Sysadmin (``tenant_id=None``) -> no filter, sees all.
    Tenant admin (``tenant_id`` set) -> exact tenant match only. Deployment-level
    (NULL-tenant) rows are not tenant-owned and are never shown to a tenant.
    """
    if tenant_id is None:
        return stmt
    return stmt.where(model.tenant_id == tenant_id)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _count_and_sample(
    session: Session,
    stmt: Any,
    model: Any,
) -> tuple[int, list[Any]]:
    """Two-query helper: COUNT(*) for the active count + a
    ``LIMIT N ORDER BY created_at DESC`` for the items sample.

    Replaces the prior pattern of materializing every matching row
    into Python and then slicing — that approach is correct for
    small tables but for a tenant with thousands of share links it
    fetches every ORM object only to count and discard most of
    them. ``COUNT(*)`` runs constant-time at the DB; the LIMITed
    SELECT bounds the items materialization.

    Order-by-created_at-desc enforces "most recent N" semantics
    that the prior unordered slice silently relied on Postgres
    physical-row order to provide.
    """
    from sqlalchemy import func

    count_stmt = sa_select(func.count()).select_from(stmt.subquery())
    active_count = int(session.execute(count_stmt).scalar() or 0)

    sample_stmt = stmt.order_by(model.created_at.desc()).limit(  # type: ignore[attr-defined]
        _MAX_ROWS_PER_CATEGORY
    )
    rows = list(session.execute(sample_stmt).scalars().all())
    return active_count, rows


def _service_accounts(session: Session, tenant_id: Optional[uuid.UUID]) -> CategorySummary:
    stmt = sa_select(ServiceAccount).where(col(ServiceAccount.deactivated_at).is_(None))
    stmt = _scope_tenant(stmt, ServiceAccount, tenant_id)
    active_count, rows = _count_and_sample(session, stmt, ServiceAccount)
    items = [
        {
            "id": str(r.id),
            "name": r.name,
            "tenant_id": str(r.tenant_id) if r.tenant_id else None,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]
    return CategorySummary(
        label="service_accounts",
        active_count=active_count,
        items=items,
    )


def _api_keys(session: Session, tenant_id: Optional[uuid.UUID]) -> CategorySummary:
    """Active = revoked_at IS NULL AND (expires_at IS NULL OR
    expires_at > now). The hashed key value is NEVER included.
    """
    now = _now()
    stmt = sa_select(ApiKey).where(
        col(ApiKey.revoked_at).is_(None),
        or_(
            col(ApiKey.expires_at).is_(None),
            ApiKey.expires_at > now,  # type: ignore[arg-type, operator]
        ),
    )
    stmt = _scope_tenant(stmt, ApiKey, tenant_id)
    active_count, rows = _count_and_sample(session, stmt, ApiKey)
    items = [
        {
            "id": str(r.id),
            "name": r.name,
            "tenant_id": str(r.tenant_id) if r.tenant_id else None,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "expires_at": r.expires_at.isoformat() if r.expires_at else None,
        }
        for r in rows
    ]
    return CategorySummary(
        label="api_keys",
        active_count=active_count,
        items=items,
    )


def _webhook_subscriptions(session: Session, tenant_id: Optional[uuid.UUID]) -> CategorySummary:
    """Active = enabled=True. The HMAC signing secret (Fernet-
    wrapped) is NEVER included."""
    stmt = sa_select(WebhookSubscription).where(col(WebhookSubscription.enabled).is_(True))
    stmt = _scope_tenant(stmt, WebhookSubscription, tenant_id)
    active_count, rows = _count_and_sample(session, stmt, WebhookSubscription)
    items = [
        {
            "id": str(r.id),
            "name": r.name,
            "url": r.url,
            "tenant_id": str(r.tenant_id) if r.tenant_id else None,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]
    return CategorySummary(
        label="webhook_subscriptions",
        active_count=active_count,
        items=items,
    )


def _share_links(session: Session, tenant_id: Optional[uuid.UUID]) -> CategorySummary:
    """Active = revoked_at IS NULL AND (expires_at IS NULL OR
    expires_at > now). The hashed token + bcrypt password hash
    are NEVER included."""
    now = _now()
    stmt = sa_select(AssetShareLink).where(
        col(AssetShareLink.revoked_at).is_(None),
        or_(
            col(AssetShareLink.expires_at).is_(None),
            AssetShareLink.expires_at > now,  # type: ignore[arg-type, operator]
        ),
    )
    stmt = _scope_tenant(stmt, AssetShareLink, tenant_id)
    active_count, rows = _count_and_sample(session, stmt, AssetShareLink)
    items = [
        {
            "id": str(r.id),
            "asset_kind": r.asset_kind,
            "asset_id": str(r.asset_id),
            "tenant_id": str(r.tenant_id) if r.tenant_id else None,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "expires_at": r.expires_at.isoformat() if r.expires_at else None,
            "max_views": r.max_views,
            "view_count": r.view_count,
            "has_password": bool(r.password_hash),
        }
        for r in rows
    ]
    return CategorySummary(
        label="share_links",
        active_count=active_count,
        items=items,
    )


def _embed_tokens(session: Session, tenant_id: Optional[uuid.UUID]) -> CategorySummary:
    now = _now()
    stmt = sa_select(AssetEmbedToken).where(
        col(AssetEmbedToken.revoked_at).is_(None),
        or_(
            col(AssetEmbedToken.expires_at).is_(None),
            AssetEmbedToken.expires_at > now,  # type: ignore[arg-type, operator]
        ),
    )
    stmt = _scope_tenant(stmt, AssetEmbedToken, tenant_id)
    active_count, rows = _count_and_sample(session, stmt, AssetEmbedToken)
    items = [
        {
            "id": str(r.id),
            "asset_kind": r.asset_kind,
            "asset_id": str(r.asset_id),
            "tenant_id": str(r.tenant_id) if r.tenant_id else None,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "expires_at": r.expires_at.isoformat() if r.expires_at else None,
            "max_views": r.max_views,
            "view_count": r.view_count,
        }
        for r in rows
    ]
    return CategorySummary(
        label="embed_tokens",
        active_count=active_count,
        items=items,
    )


def _audit_destinations(session: Session, tenant_id: Optional[uuid.UUID]) -> CategorySummary:
    """Audit destinations are themselves a credential surface
    (HMAC + Bearer token) but only the URL/kind/name are surfaced
    here — never the encrypted auth_header_value or hmac_secret."""
    stmt = sa_select(AuditDestination).where(col(AuditDestination.enabled).is_(True))
    stmt = _scope_tenant(stmt, AuditDestination, tenant_id)
    active_count, rows = _count_and_sample(session, stmt, AuditDestination)
    items = [
        {
            "id": str(r.id),
            "name": r.name,
            "url": r.url,
            "kind": r.kind,
            "tenant_id": str(r.tenant_id) if r.tenant_id else None,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "auth_header_set": bool(r.auth_header_value),
        }
        for r in rows
    ]
    return CategorySummary(
        label="audit_destinations",
        active_count=active_count,
        items=items,
    )


def collect_security_review(
    session: Session, tenant_id: Optional[uuid.UUID]
) -> SecurityReviewReport:
    """Per-tenant capability-surface rollup.

    ``tenant_id=None`` is sysadmin scope (sees all rows across
    every tenant). Any other value scopes to exactly that tenant's rows.

    Read-only. The function does NOT mutate any row, does NOT emit
    audit events (caller's responsibility), and does NOT consult
    the request contextvar (caller chooses scope explicitly).
    """
    return SecurityReviewReport(
        tenant_id=tenant_id,
        collected_at=_now(),
        categories=[
            _service_accounts(session, tenant_id),
            _api_keys(session, tenant_id),
            _webhook_subscriptions(session, tenant_id),
            _share_links(session, tenant_id),
            _embed_tokens(session, tenant_id),
            _audit_destinations(session, tenant_id),
        ],
    )


_CATEGORY_LABELS = (
    "service_accounts",
    "api_keys",
    "webhook_subscriptions",
    "share_links",
    "embed_tokens",
    "audit_destinations",
)


def empty_security_review() -> SecurityReviewReport:
    """A report with every category present and nothing active.

    Returned to a caller whose tenant cannot be resolved: they are shown the
    review's shape but none of the deployment's rows.
    """
    return SecurityReviewReport(
        tenant_id=None,
        collected_at=_now(),
        categories=[CategorySummary(label=label, active_count=0) for label in _CATEGORY_LABELS],
    )


__all__ = [
    "CategorySummary",
    "SecurityReviewReport",
    "collect_security_review",
    "empty_security_review",
]
