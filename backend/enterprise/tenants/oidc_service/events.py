"""Tenant OIDC snapshots, revision rows, and domain events."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlmodel import Session

from backend.models.events.domain_events import DomainEvent
from backend.models.tenants.oidc_config_revisions import TenantOidcConfigRevision
from backend.models.tenants.oidc_configs import TenantOidcConfig
from backend.modules.events.bus import publish_and_persist

_SNAPSHOT_FIELDS: tuple[str, ...] = (
    "provider_url",
    "client_id",
    "client_secret_encrypted",
    "scopes",
    "provider_name",
    "enabled",
    "allowed_email_domains",
    "auto_create_users",
    "require_invitation",
    "require_verified_domain",
)

_EVENT_SAFE_FIELDS: tuple[str, ...] = tuple(
    f for f in _SNAPSHOT_FIELDS if f != "client_secret_encrypted"
)


def _snapshot_of(config: Optional[TenantOidcConfig]) -> Optional[dict[str, Any]]:
    if config is None:
        return None
    return {field: getattr(config, field) for field in _SNAPSHOT_FIELDS}


def _record_revision(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    config_id: uuid.UUID,
    verb: str,
    snapshot: Optional[dict[str, Any]],
    actor_id: Optional[uuid.UUID],
) -> TenantOidcConfigRevision:
    row = TenantOidcConfigRevision(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        config_id=config_id,
        verb=verb,  # type: ignore[arg-type]
        snapshot=snapshot,
        actor_id=actor_id,
    )
    session.add(row)
    session.flush()
    return row


def _diff_event_payload(
    *,
    before: Optional[dict[str, Any]],
    after: Optional[dict[str, Any]],
    revision_id: uuid.UUID,
) -> dict[str, Any]:
    """Compute a secret-safe changed-fields payload for an event."""
    changed: list[str] = []
    if before is None and after is not None:
        changed = list(_EVENT_SAFE_FIELDS)
    elif before is not None and after is None:
        changed = list(_EVENT_SAFE_FIELDS)
    elif before is not None and after is not None:
        for field in _EVENT_SAFE_FIELDS:
            if before.get(field) != after.get(field):
                changed.append(field)

    secret_before = (before or {}).get("client_secret_encrypted")
    secret_after = (after or {}).get("client_secret_encrypted")
    secret_changed = secret_before != secret_after

    return {
        "revision_id": str(revision_id),
        "fields_changed": sorted(changed),
        "client_secret_changed": secret_changed,
    }


def _emit_event(
    session: Session,
    *,
    verb: str,
    tenant_id: uuid.UUID,
    payload: dict[str, Any],
    actor_id: Optional[uuid.UUID],
) -> None:
    """Emit a tenant-bound ``tenant_oidc.<verb>`` domain event."""
    payload_full: dict[str, Any] = {"tenant_id": str(tenant_id)}
    payload_full.update(payload)
    publish_and_persist(
        session,
        DomainEvent(
            verb=f"tenant_oidc.{verb}",
            actor_id=actor_id,
            payload=payload_full,
            tenant_id=tenant_id,
        ),
    )
