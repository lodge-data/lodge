"""Manual materialization routes for admin assets."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, status

from backend.api.admin_assets.execution_helpers import (
    _record_run_failures,
    _validate_dynamic_partition_keys,
)
from backend.api.admin_assets.query_helpers import (
    _safe_asset_key_preview,
)
from backend.api.admin_assets.schemas import (
    AssetRunResultResponse,
    MaterializeRequest,
    MaterializeResponse,
)
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ops.audit_log import record_event
from backend.modules.asset_graph import (
    AssetNotFoundError,
    DynamicPartitionsSpec,
    get_asset,
)
from backend.modules.asset_graph.assets import ensure_asset_registrations
from backend.modules.asset_graph.dispatch import UnknownPartitionKeyError

router = APIRouter()
logger = logging.getLogger(__name__)


@router.post(
    "/assets/{asset_key}/materialize",
    response_model=MaterializeResponse,
    status_code=status.HTTP_200_OK,
)
def materialize_asset(
    asset_key: str,
    body: MaterializeRequest,
    admin: AuthUser = Depends(
        require_tenant_capability("tenant.asset.manage", read_tenant_records=True)
    ),
) -> MaterializeResponse:
    """Trigger a synchronous materialization of one asset.

    For partitioned assets, an optional ``partition_key`` body
    field selects the partition. The dispatcher cascades the same
    key to upstream assets that share the partition spec.

    Synchronous-but-bounded: the HTTP request blocks until the
    runner finishes, so admins see the run-result inline. Declared
    as plain ``def`` (not ``async def``) so FastAPI runs it in a
    threadpool — a ``async def`` handler would block the event
    loop on the runner's blocking SQL + (transitively) HTTP calls
    and starve every other concurrent request on the worker.

    Returns the per-asset summary in the same shape the runner
    produces — the admin UI renders status + error + duration
    inline next to each asset's row. Records an
    ``admin.asset.materialize`` audit event before commit so the
    mutation is traceable to the calling admin.
    """
    ensure_asset_registrations()
    try:
        defn = get_asset(asset_key)
    except AssetNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"asset {_safe_asset_key_preview(asset_key)!r} not registered",
        ) from exc

    if body.partition_key is not None and defn.partitions is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"asset {_safe_asset_key_preview(asset_key)!r} is unpartitioned; "
                "remove partition_key from the request body."
            ),
        )

    if body.partition_key is None and isinstance(defn.partitions, DynamicPartitionsSpec):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"asset {_safe_asset_key_preview(asset_key)!r} is dynamically "
                f"partitioned on dimension {defn.partitions.name!r}; "
                "supply partition_key in the request body."
            ),
        )

    with get_session() as session:
        # Confine a tenant-scoped admin to partition keys whose backing
        # row is in their tenant (matches the stale-repair and backfill
        # siblings); a system admin (no ambient tenant) is unrestricted.
        if body.partition_key is not None and isinstance(defn.partitions, DynamicPartitionsSpec):
            _validate_dynamic_partition_keys(
                session,
                spec=defn.partitions,
                keys=[body.partition_key],
                project_id=None,
                tenant_id=get_tenant_id(),
            )
        try:
            import backend.api.admin_assets.router as admin_assets_facade

            run = admin_assets_facade.dispatch_single_asset(
                session,
                asset_key,
                partition_key=body.partition_key,
            )
        except UnknownPartitionKeyError as exc:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"partition_key not registered for asset "
                    f"{_safe_asset_key_preview(asset_key)!r}: {exc}"
                ),
            ) from exc
        except (ValueError, RuntimeError) as exc:
            # ``dispatch_single_asset`` raises these for
            # graph-build failures + missing-asset races between
            # the registry check above and the dispatch call.
            # Convert to a sanitized 500 so the raw exception
            # message — which may carry internal asset-key /
            # graph-cycle detail — doesn't reach the client.
            session.rollback()
            logger.warning(
                "materialize dispatch failed for asset_key=%s: %s",
                _safe_asset_key_preview(asset_key),
                exc,
            )
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="asset graph dispatch failed; see worker logs",
            ) from exc
        except Exception:
            session.rollback()
            raise

        _record_run_failures(
            session,
            run=run,
            source="manual",
            partition_key=body.partition_key,
            tenant_id=get_tenant_id(),
        )

        # Record the audit trail on the same session so the audit
        # row + the asset's side-effects commit atomically. Other
        # admin mutation endpoints (admin.py / admin_invitations)
        # follow this pattern; this endpoint shouldn't be the
        # exception that leaves admin actions on this surface
        # invisible.
        record_event(
            session=session,
            event_type="admin.asset.materialize",
            actor=admin,
            outcome=("success" if run.failed == 0 else "partial_failure"),
            target_type="asset",
            target_id=asset_key,
            details={
                "partition_key": body.partition_key,
                "succeeded": run.succeeded,
                "failed": run.failed,
                "skipped": run.skipped,
                "asset_keys_dispatched": [r.key for r in run.per_asset],
            },
        )
        session.commit()

    return MaterializeResponse(
        asset_key=asset_key,
        partition_key=body.partition_key,
        succeeded=run.succeeded,
        failed=run.failed,
        skipped=run.skipped,
        per_asset=[
            AssetRunResultResponse(
                key=r.key,
                status=r.status.value,
                error=r.error,
                duration_ms=r.duration_ms,
            )
            for r in run.per_asset
        ],
    )
