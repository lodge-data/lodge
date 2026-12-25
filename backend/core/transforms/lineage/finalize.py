"""Transform finalization fan-out."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.exc import DBAPIError, PendingRollbackError
from sqlalchemy.orm.exc import StaleDataError
from sqlmodel import Session

from backend.core.transforms.errors import TransformAccessRefreshing
from backend.core.transforms.lineage.emitter_helpers import _resolved_input_ref
from backend.core.transforms.lineage.emitters import emit_transform_lineage
from backend.core.transforms.lineage.types import OutputCellLineage, _coerce_kind
from backend.models.projects.projects import get_project_tenant_id
from backend.models.transforms import Transform
from backend.modules.assets import AssetKind
from backend.modules.lineage.service import EdgeEndpointNotVisible
from backend.modules.permissions.data_access.record_holds import asset_held

# PostgreSQL's insufficient_privilege: what a row-level security policy raises
# when it refuses a new row.
_RLS_REFUSED = "42501"


def finalize_transform_run(
    session: Session,
    transform: Transform,
    *,
    output_asset_kind: str,
    output_asset_id: uuid.UUID,
    row_count: int,
    granular_lineage: list[OutputCellLineage] | None = None,
    output_transaction_id: uuid.UUID | None = None,
    downstream_policy: str | None = None,
    resolved_input_assets: list[Any] | None = None,
    materialization_context: dict[str, Any] | None = None,
) -> None:
    """Run the post-materialization fan-out shared by every
    executor: stamp ``last_run_at``, emit lineage edges, emit
    materialization event.

    Centralized here so future executors (R/Julia/dbt-
    shim) inherit the full fan-out by calling one helper instead of
    remembering to add three inline shims. Without this, the
    scheduler's "did this transform recently run?" check silently
    breaks for any executor that forgets to stamp ``last_run_at`` —
    the scheduler keeps re-firing every tick.

    The lineage emit's SAVEPOINT continues to isolate its own
    failure; ``last_run_at`` lives in the outer transaction
    alongside the stamping of ``output_asset_kind/id``.

    The ``output_asset_kind``/``output_asset_id`` stamp belongs here rather
    than in each executor because it and ``last_run_at`` must land on the same
    row: inside a project branch that row is a working copy, and an executor
    that stamped its own fields first would be writing the inherited Main row.
    """
    from backend.models.base import utcnow
    from backend.modules.project_branches.copy_on_write import ensure_working_copy

    transform = ensure_working_copy(
        session,
        transform,
        resource_kind="transform",
        display_name=transform.display_name,
    )
    if transform.tenant_id is None:
        transform.tenant_id = get_project_tenant_id(session, transform.project_id)
    transform.last_run_at = utcnow()
    transform.output_asset_kind = output_asset_kind
    transform.output_asset_id = output_asset_id
    session.add(transform)
    # A refused flush expires the transform, so keep what the refusal check reads.
    transform_id = transform.id
    declared_inputs = list(transform.inputs or [])

    try:
        emit_transform_lineage(
            session,
            transform,
            output_asset_kind=output_asset_kind,
            output_asset_id=output_asset_id,
            row_count=row_count,
            granular_lineage=granular_lineage,
            output_transaction_id=output_transaction_id,
            downstream_policy=downstream_policy,
            resolved_input_assets=resolved_input_assets,
            materialization_context=materialization_context,
        )
    except (DBAPIError, StaleDataError, EdgeEndpointNotVisible) as exc:
        # An edge is written only when both of its ends are visible, and the
        # run's stamp only when it can see its transform. A refresh that starts
        # mid-run hides rows the run could read when it began. Which of these
        # it trips first depends on what the session had cached. The run is
        # not done until its lineage lands, so it waits.
        if isinstance(exc, DBAPIError) and getattr(exc.orig, "pgcode", None) != _RLS_REFUSED:
            raise
        endpoints = _lineage_endpoints(
            transform_id,
            declared_inputs,
            output_asset_kind=output_asset_kind,
            output_asset_id=output_asset_id,
            resolved_input_assets=resolved_input_assets,
            granular_lineage=granular_lineage,
        )
        try:
            refreshing = _any_refreshing(session, endpoints)
        except PendingRollbackError:
            # A refused flush ended the transaction; it can only roll back now.
            session.rollback()
            refreshing = _any_refreshing(session, endpoints)
        if not refreshing:
            raise
        raise TransformAccessRefreshing(
            "This transform's lineage could not be recorded while project access updates. "
            "Run it again once the update finishes."
        ) from exc


def _any_refreshing(session: Session, endpoints: dict[AssetKind, set[uuid.UUID]]) -> bool:
    return any(asset_held(session, kind, ids) for kind, ids in endpoints.items())


def _lineage_endpoints(
    transform_id: uuid.UUID,
    declared_inputs: list[Any],
    *,
    output_asset_kind: str,
    output_asset_id: uuid.UUID,
    resolved_input_assets: list[Any] | None,
    granular_lineage: list[OutputCellLineage] | None,
) -> dict[AssetKind, set[uuid.UUID]]:
    """Every asset at an end of the edges this run writes, by kind.

    Malformed inputs are left out silently; the emitter already reported them.
    """

    endpoints: dict[AssetKind, set[uuid.UUID]] = {AssetKind.TRANSFORM: {transform_id}}

    def add(kind: AssetKind | None, asset_id: Any) -> None:
        if kind is None:
            return
        try:
            endpoints.setdefault(kind, set()).add(uuid.UUID(str(asset_id)))
        except (TypeError, ValueError):
            return

    add(_coerce_kind(output_asset_kind), output_asset_id)
    for entry in declared_inputs:
        if isinstance(entry, dict):
            add(_coerce_kind(entry.get("kind")), entry.get("id"))
    for asset in resolved_input_assets or []:
        parsed = _resolved_input_ref(asset)
        if parsed is not None:
            add(parsed[0], parsed[1])
    for edge in granular_lineage or []:
        add(edge.upstream_kind, edge.upstream_id)
    return endpoints


__all__ = ["finalize_transform_run"]
