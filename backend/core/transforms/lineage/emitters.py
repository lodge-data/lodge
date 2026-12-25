"""Transform lineage edge and materialization emitters."""

from __future__ import annotations

import logging
import sys
import uuid
from typing import Any

from sqlmodel import Session

from backend.core.transforms.lineage.emitter_helpers import (
    _declared_input_ref,
    _emitter_from_materialization_context,
    _normalize_materialization_context,
    _operation_metadata,
    _resolved_input_ref,
    _source_asset_in_project,
)
from backend.core.transforms.lineage.types import (
    _EDGE_TYPE,
    _EDGE_TYPE_TRANSFORM_INPUT,
    _EDGE_TYPE_TRANSFORM_OUTPUT,
    MAX_GRANULAR_LINEAGE_EDGES,
    OutputCellLineage,
    _coerce_kind,
)
from backend.models.transforms import Transform
from backend.modules.assets import AssetKind
from backend.modules.events import build_domain_event, publish_and_persist
from backend.modules.lineage.materialization_contract import build_materialization_event_payload
from backend.modules.lineage.service import (
    MaterializationMetadataTooLargeError,
    record_materialization,
)
from backend.modules.lineage.service import (
    record_edge as _service_record_edge,
)

logger = logging.getLogger(__name__)


def record_edge(*args: Any, **kwargs: Any) -> Any:
    facade = sys.modules.get("backend.core.transforms.lineage")
    delegate = getattr(facade, "record_edge", _service_record_edge)
    return delegate(*args, **kwargs)



def emit_transform_lineage(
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
    """Emit asset edges + materialization event for a successful
    transform run. SAVEPOINT-isolated so failures roll back cleanly
    before propagating to the caller.

    Inputs without a parseable ``kind``/``id`` are SKIPPED with a
    warning (rather than raising) so a single bad input pointer
    doesn't block lineage for the rest. The API-boundary validators
    reject malformed inputs so we should rarely see this path;
    defense-in-depth for stale rows or hand-edited JSONB.
    """
    output_kind = _coerce_kind(output_asset_kind)
    if output_kind is None:
        logger.warning(
            "transform %s has unrecognized output_asset_kind=%r; skipping lineage emission",
            transform.id,
            output_asset_kind,
        )
        return

    declared_inputs = list(transform.inputs or [])
    resolved_inputs = list(resolved_input_assets or [])
    context = _normalize_materialization_context(materialization_context)
    emitter = _emitter_from_materialization_context(context)
    with session.begin_nested():
        edges_emitted = 0
        lineage_inputs: list[tuple[AssetKind, uuid.UUID, dict[str, Any]]] = []
        seen_inputs: set[tuple[AssetKind, uuid.UUID]] = set()
        for entry in declared_inputs:
            if not isinstance(entry, dict):
                logger.warning("transform %s input is not a dict; skipping", transform.id)
                continue
            if entry.get("mode") == "query" or isinstance(entry.get("where"), dict):
                continue
            parsed = _declared_input_ref(transform, entry)
            if parsed is None:
                continue
            key = (parsed[0], parsed[1])
            if key in seen_inputs:
                continue
            seen_inputs.add(key)
            lineage_inputs.append(parsed)

        for asset in resolved_inputs:
            parsed = _resolved_input_ref(asset)
            if parsed is None:
                continue
            key = (parsed[0], parsed[1])
            if key in seen_inputs:
                continue
            seen_inputs.add(key)
            lineage_inputs.append(parsed)

        for input_kind, input_id, input_metadata in lineage_inputs:
            # Defense-in-depth project guard. The executor call
            # sites already validate cross-project at input
            # resolution, but this helper may be called from a
            # future backfill / restore / test-fixture path that
            # bypasses those gates. Without this guard, a hand-
            # edited transform.inputs JSONB could land a
            # derived_from edge from another project's asset into
            # this project's output.
            #
            if not _source_asset_in_project(session, input_kind, input_id, transform):
                continue
            record_edge(
                session,
                upstream_kind=input_kind,
                upstream_id=input_id,
                downstream_kind=output_kind,
                downstream_id=output_asset_id,
                edge_type=_EDGE_TYPE,
                edge_metadata={
                    "transform_id": str(transform.id),
                    "transform_kind": transform.kind,
                    **_operation_metadata(transform),
                    **input_metadata,
                },
                tenant_id=transform.tenant_id,
                created_by=transform.created_by,
                emitter=emitter,
            )
            edges_emitted += 1

            # Also emit INPUT -> TRANSFORM and TRANSFORM -> OUTPUT
            # so the Transform itself appears as a first-class graph
            # node. The original DATATABLE -> DATATABLE edge above
            # stays as a denormalized convenience for callers that
            # walk only across DataTables.
            record_edge(
                session,
                upstream_kind=input_kind,
                upstream_id=input_id,
                downstream_kind=AssetKind.TRANSFORM,
                downstream_id=transform.id,
                edge_type=_EDGE_TYPE_TRANSFORM_INPUT,
                edge_metadata={
                    "transform_kind": transform.kind,
                    **_operation_metadata(transform),
                    **input_metadata,
                },
                tenant_id=transform.tenant_id,
                created_by=transform.created_by,
                emitter=emitter,
            )

        # One TRANSFORM -> OUTPUT edge per finalize call. Outside
        # the per-input loop because it's keyed on (transform,
        # output), not on inputs.
        record_edge(
            session,
            upstream_kind=AssetKind.TRANSFORM,
            upstream_id=transform.id,
            downstream_kind=output_kind,
            downstream_id=output_asset_id,
            edge_type=_EDGE_TYPE_TRANSFORM_OUTPUT,
            edge_metadata={
                "transform_kind": transform.kind,
                **_operation_metadata(transform),
            },
            tenant_id=transform.tenant_id,
            created_by=transform.created_by,
            emitter=emitter,
        )

        # Materialization event — append-only; every run lands a
        # fresh row. The freshness layer reads ``MAX(emitted_at)``
        # per asset, so multiple events stack cleanly.
        try:
            metadata = build_materialization_event_payload(
                base={
                    "transform_id": str(transform.id),
                    "transform_name": transform.display_name,
                    "transform_kind": transform.kind,
                    **_operation_metadata(transform),
                    "row_count": int(row_count),
                    # Audit trail: both numbers reported
                    # independently so a compliance audit can
                    # spot when ``declared > emitted`` (some
                    # input was malformed or cross-project and
                    # got skipped).
                    "declared_input_count": len(declared_inputs),
                    "emitted_input_count": edges_emitted,
                    "resolved_input_count": len(lineage_inputs),
                },
                producer_kind="transform",
                producer_id=transform.id,
                materialization_role="transform_output",
                target_asset_kind=output_kind,
                target_asset_id=output_asset_id,
                target_mode="commit_existing" if output_transaction_id else "create_asset",
                transaction_id=output_transaction_id,
                downstream_policy=downstream_policy,
                materialization_context=context,
            )
            record_materialization(
                session,
                asset_kind=output_kind,
                asset_id=output_asset_id,
                # Transforms aren't pipeline runs; the
                # asset_materializations.run_id column is a FK
                # to pipeline_runs which transforms don't
                # populate. The transform identity lives in the
                # ``transform_id`` metadata field instead.
                run_id=None,
                metadata=metadata,
                tenant_id=transform.tenant_id,
                project_id=transform.project_id,
                emitter=emitter,
            )
        except MaterializationMetadataTooLargeError:
            # display_name is the only producer-controlled field;
            # if it's pathologically large the metadata cap fires.
            # Re-emit without the name so the freshness signal
            # still lands.
            logger.warning(
                "transform %s materialization metadata too large; retrying without display_name",
                transform.id,
            )
            try:
                metadata = build_materialization_event_payload(
                    base={
                        "transform_id": str(transform.id),
                        "transform_kind": transform.kind,
                        **_operation_metadata(transform),
                        "row_count": int(row_count),
                        "input_count": edges_emitted,
                    },
                    producer_kind="transform",
                    producer_id=transform.id,
                    materialization_role="transform_output",
                    target_asset_kind=output_kind,
                    target_asset_id=output_asset_id,
                    target_mode="commit_existing" if output_transaction_id else "create_asset",
                    transaction_id=output_transaction_id,
                    downstream_policy=downstream_policy,
                    materialization_context=context,
                )
                record_materialization(
                    session,
                    asset_kind=output_kind,
                    asset_id=output_asset_id,
                    run_id=None,
                    metadata=metadata,
                    tenant_id=transform.tenant_id,
                    project_id=transform.project_id,
                    emitter=emitter,
                )
            except Exception:  # noqa: BLE001
                # Both branches failed. Log explicitly here so
                # the operator log shows the secondary failure
                # — without this, the outer SAVEPOINT rollback
                # below would surface as a generic "lineage
                # emit failed" without any indication that the
                # fallback was ever attempted.
                logger.exception(
                    "transform %s fallback materialization also "
                    "failed; the freshness signal is lost for "
                    "this run",
                    transform.id,
                )
                raise

        if output_kind == AssetKind.DATATABLE and output_transaction_id is None:
            payload = build_materialization_event_payload(
                base={
                    "transform_id": str(transform.id),
                    "transform_kind": transform.kind,
                    **_operation_metadata(transform),
                    "row_count": int(row_count),
                    "source": "transform_lineage",
                },
                producer_kind="transform",
                producer_id=transform.id,
                materialization_role="transform_output",
                target_asset_kind=AssetKind.DATATABLE,
                target_asset_id=output_asset_id,
                target_mode="create_asset",
                downstream_policy=downstream_policy,
                materialization_context=context,
            )
            publish_and_persist(
                session,
                build_domain_event(
                    actor_id=transform.created_by,
                    verb="datatable.materialized",
                    asset_kind=AssetKind.DATATABLE.value,
                    asset_id=output_asset_id,
                    project_id=transform.project_id,
                    tenant_id=transform.tenant_id,
                    payload=payload,
                ),
            )

        logger.info(
            "transform %s lineage emitted: edges=%d output=%s/%s",
            transform.id,
            edges_emitted,
            output_kind.value,
            output_asset_id,
        )

    if granular_lineage:
        emit_transform_granular_lineage(
            session,
            transform,
            output_asset_kind=output_kind,
            output_asset_id=output_asset_id,
            output_transaction_id=output_transaction_id,
            edges=granular_lineage,
            materialization_context=context,
        )


def emit_transform_granular_lineage(
    session: Session,
    transform: Transform,
    *,
    output_asset_kind: AssetKind,
    output_asset_id: uuid.UUID,
    output_transaction_id: uuid.UUID | None,
    edges: list[OutputCellLineage],
    materialization_context: dict[str, Any] | None = None,
) -> None:
    """Emit cell-level transform lineage from a parsed sidecar."""

    with session.begin_nested():
        emitted = 0
        context = _normalize_materialization_context(materialization_context)
        emitter = _emitter_from_materialization_context(context)
        for edge in edges[:MAX_GRANULAR_LINEAGE_EDGES]:
            if not _source_asset_in_project(
                session,
                edge.upstream_kind,
                edge.upstream_id,
                transform,
            ):
                continue
            downstream_locator: dict[str, Any] = {
                "cell": {"row_key": edge.row_key, "column": edge.output_column}
            }
            if output_transaction_id is not None:
                downstream_locator["transaction_id"] = str(output_transaction_id)
            record_edge(
                session,
                upstream_kind=edge.upstream_kind,
                upstream_id=edge.upstream_id,
                downstream_kind=output_asset_kind,
                downstream_id=output_asset_id,
                edge_type=edge.edge_type,
                edge_metadata={
                    "transform_id": str(transform.id),
                    "transform_kind": transform.kind,
                    **_operation_metadata(transform),
                    "granularity": "cell",
                },
                locator=edge.source_locator,
                downstream_locator=downstream_locator,
                tenant_id=transform.tenant_id,
                created_by=transform.created_by,
                emitter=emitter,
            )
            emitted += 1
        logger.info(
            "transform %s granular lineage emitted: edges=%d output=%s/%s",
            transform.id,
            emitted,
            output_asset_kind.value,
            output_asset_id,
        )

