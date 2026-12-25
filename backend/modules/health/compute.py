"""Health metric computation.

One source-of-truth helper that turns an ``AssetDescriptor`` into a
fixed set of metric rows. The scheduled worker's task handler
calls this per asset; future manual or on-demand callers hit the same
entrypoint.

Metrics emitted per asset:

- ``size`` — the registry's canonical size metric for the kind, coerced
  to an integer count (``row_count`` for datatables, ``chunk_count``
  for documents, ``mention_count`` for entities). Kinds without a
  size column emit ``{"value": null}`` so the row is still present
  and the dashboard can tell "measured but empty" from "never
  measured".
- ``upstream_count`` / ``downstream_count`` — one-hop edge counts from
  the ``asset_edges`` table.
- ``lineage_status`` — derived label: ``"isolated"`` (no edges),
  ``"source"`` (downstream only), ``"terminal"`` (upstream only),
  ``"intermediate"`` (both). Lets the dashboard tile a quick visual
  without re-joining the edge table.

Design notes:

- The function is intentionally small and pure: it takes a descriptor
  + session, writes rows, returns the count of metrics written. No
  batching today — cost is ~4 DB round trips per asset, which at the
  current hundreds-of-assets-per-tenant scale is fine and keeps the
  code obvious. The scheduled task commits once after the loop.
- Fails open: a per-asset compute error is logged and skipped so the
  worker's blast radius is one asset, not the whole tenant.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Session

from backend.modules.assets import AssetKind
from backend.modules.assets.descriptor import AssetDescriptor
from backend.modules.health.service import record_health
from backend.modules.lineage import downstream_of, upstream_of

logger = logging.getLogger(__name__)


def compute_asset_health(
    session: Session,
    descriptor: AssetDescriptor,
    *,
    tenant_id: Optional[uuid.UUID] = None,
    now: Optional[datetime] = None,
) -> int:
    """Compute + persist the canonical health metrics for one asset.

    Returns the number of metric rows written. Swallows exceptions so
    a single-asset failure doesn't poison the caller's iteration.
    """
    now = now or datetime.now(timezone.utc)
    try:
        kind = AssetKind(descriptor.kind)
    except ValueError:
        logger.warning(
            "compute_asset_health: unknown kind %r for asset %s — skipping",
            descriptor.kind,
            descriptor.id,
        )
        return 0

    try:
        effective_tenant_id = tenant_id if tenant_id is not None else descriptor.tenant_id
        upstream = upstream_of(
            session,
            asset_kind=kind,
            asset_id=descriptor.id,
            tenant_id=effective_tenant_id,
        )
        downstream = downstream_of(
            session,
            asset_kind=kind,
            asset_id=descriptor.id,
            tenant_id=effective_tenant_id,
        )
        up_count = len(upstream)
        down_count = len(downstream)

        record_health(
            session,
            asset_kind=kind,
            asset_id=descriptor.id,
            metric_name="size",
            value={"value": descriptor.size_metric},
            computed_at=now,
            tenant_id=effective_tenant_id,
        )
        record_health(
            session,
            asset_kind=kind,
            asset_id=descriptor.id,
            metric_name="upstream_count",
            value={"count": up_count},
            computed_at=now,
            tenant_id=effective_tenant_id,
        )
        record_health(
            session,
            asset_kind=kind,
            asset_id=descriptor.id,
            metric_name="downstream_count",
            value={"count": down_count},
            computed_at=now,
            tenant_id=effective_tenant_id,
        )
        record_health(
            session,
            asset_kind=kind,
            asset_id=descriptor.id,
            metric_name="lineage_status",
            value={"status": _lineage_status(up_count, down_count)},
            computed_at=now,
            tenant_id=effective_tenant_id,
        )
        return 4
    except Exception:
        logger.exception(
            "compute_asset_health: failed for %s/%s — skipping",
            descriptor.kind,
            descriptor.id,
        )
        return 0


def _lineage_status(upstream: int, downstream: int) -> str:
    if upstream == 0 and downstream == 0:
        return "isolated"
    if downstream == 0:
        return "terminal"
    if upstream == 0:
        return "source"
    return "intermediate"
