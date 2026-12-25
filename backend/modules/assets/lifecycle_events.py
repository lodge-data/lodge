"""Canonical asset lifecycle domain events.

Every product surface that creates a registry-backed asset should call
these helpers instead of hand-rolling ``DomainEvent`` rows. Webhooks,
activity, search, and future downstream consumers can then subscribe to
one stable lifecycle vocabulary across asset kinds.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.models.events.domain_events import DomainEvent
from backend.modules.assets import AssetKind
from backend.modules.events.bus import emit_domain_event
from backend.modules.events.registry import get_event_spec

ASSET_CREATED = get_event_spec("asset.created")


def publish_asset_created(
    session: Session,
    *,
    asset_kind: AssetKind | str,
    asset_id: uuid.UUID,
    project_id: uuid.UUID | None,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    payload: dict[str, Any] | None = None,
) -> DomainEvent:
    """Persist the canonical asset-created event.

    ``asset_kind`` is duplicated in both the top-level discriminator and
    payload so webhook receivers can filter by either the envelope or
    body without needing Lodge internals.
    """
    kind = asset_kind.value if isinstance(asset_kind, AssetKind) else str(asset_kind)
    event_payload = {**(payload or {}), "asset_kind": kind}
    return emit_domain_event(
        session,
        ASSET_CREATED,
        asset_kind=kind,
        asset_id=asset_id,
        project_id=project_id,
        tenant_id=tenant_id,
        actor_id=actor_id,
        payload=event_payload,
    )


__all__ = ["publish_asset_created"]
