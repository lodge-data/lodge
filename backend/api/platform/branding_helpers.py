"""Public-safe branding resolver for unauth embed + share endpoints.

The embed and share-link redeem endpoints both render an external
landing page that should carry the customer's brand. This module
resolves the asset's tenant from a loaded ORM row and projects
:class:`PublicBrandingRead` into the public-safe subset that's
acceptable for an anonymous response payload.

The whitelist is intentional: ``support_email``, ``logo_content_type``,
and any internal-only branding flags are NEVER returned. Only the
fields a public landing page needs to brand itself ship.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Optional

from sqlmodel import Session

from backend.models.projects.projects import get_project_tenant_id
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.branding import public_branding_from_tenant

logger = logging.getLogger(__name__)


def _public_branding_dict(tenant: Tenant) -> dict[str, Any]:
    """Project a tenant into the public branding dict that ships
    inside embed + share-link payloads.

    Delegates to :class:`PublicBrandingRead` (the canonical public
    surface used by ``/api/branding``) and excludes only the field
    that has a documented anti-leak rationale: ``support_email``.
    Using ``model_dump(exclude=...)`` rather than a hand-rolled
    field-by-field copy means a future addition to
    ``PublicBrandingRead`` (a new color slot, a new theme token)
    flows into embed payloads automatically — no risk of the embed
    surface silently diverging from the authenticated branding
    surface as the schema evolves.

    Why ``support_email`` is dropped: embed pages render to anonymous
    visitors who arrived via a token that may have been obtained
    from a third party. Leaking the customer's ops contact email to
    that audience would create a phishing target.
    """
    branding = public_branding_from_tenant(tenant)
    return branding.model_dump(exclude={"support_email"})


def resolve_asset_tenant_branding(session: Session, asset: Any) -> Optional[dict[str, Any]]:
    """Return the public branding dict for the asset's tenant, or
    ``None`` when the asset has no resolvable tenant binding.

    Resolution order:

    1. ``asset.project_id`` -> ``Project.tenant_id`` (the canonical
       binding per AGENTS.md: child rows derive tenant_id from the
       parent project, not from a directly-stored value that could
       desync after admin bypass + X-Tenant-Id poisoning).
    2. ``asset.tenant_id`` directly — ONLY when no project binding
       is available (e.g. tenant-scoped assets that have no project).

    The reversed order matters: if ``asset.tenant_id`` differs from
    ``project.tenant_id`` due to a migration gap or a poisoned write,
    trusting the asset-level value would surface Tenant B's branding
    on a publication that belongs to Tenant A's project. Project-
    derived resolution closes that desync window for any asset that
    has a project binding.

    Returns ``None`` rather than raising for missing rows so the
    embed/share payload always renders, even if the operator hasn't
    configured branding (the frontend falls back to neutral Lodge
    branding in that case).
    """
    tenant_id: Optional[uuid.UUID] = None
    project_id = getattr(asset, "project_id", None)
    if project_id is not None:
        tenant_id = get_project_tenant_id(session, project_id)
    if tenant_id is None:
        tenant_id = getattr(asset, "tenant_id", None)
    if tenant_id is None:
        return None
    tenant = session.get(Tenant, tenant_id)
    if tenant is None or tenant.deleted_at is not None:
        return None
    return _public_branding_dict(tenant)


__all__ = ["resolve_asset_tenant_branding"]
