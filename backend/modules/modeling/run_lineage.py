"""Model run provenance, including exact input and output table snapshots."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.models.assets.edges import EMITTER_KIND_SYSTEM, EmitterEnvelope
from backend.models.modeling.lifecycle import ModelRun
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge


def _record_model_lineage_edge(
    session: Session,
    *,
    run: ModelRun,
    upstream_kind: AssetKind,
    upstream_id: uuid.UUID,
    downstream_kind: AssetKind,
    downstream_id: uuid.UUID,
    edge_type: str,
    locator: dict[str, Any] | None = None,
    downstream_locator: dict[str, Any] | None = None,
) -> None:
    record_edge(
        session,
        upstream_kind=upstream_kind,
        upstream_id=upstream_id,
        downstream_kind=downstream_kind,
        downstream_id=downstream_id,
        edge_type=edge_type,
        edge_metadata={
            "source": "model_lifecycle",
            "model_run_id": str(run.id),
            "model_version_id": (
                str(run.output_model_version_id or run.source_model_version_id)
                if run.output_model_version_id or run.source_model_version_id
                else None
            ),
            "input_manifest_sha256": run.input_manifest_sha256,
            "result_manifest_sha256": run.result_manifest_sha256,
        },
        tenant_id=run.tenant_id,
        locator=locator,
        downstream_locator=downstream_locator,
        emitter=EmitterEnvelope(
            emitter_kind=EMITTER_KIND_SYSTEM,
            user_id=run.requested_by,
            tool_name="model_lifecycle.finalization",
            run_id=run.id,
        ),
    )


def record_training_lineage(session: Session, run: ModelRun) -> None:
    for binding in run.input_bindings:
        if binding.get("role") != "train":
            continue
        if binding.get("kind") == "video":
            _record_model_lineage_edge(
                session,
                run=run,
                upstream_kind=AssetKind.VIDEO,
                upstream_id=uuid.UUID(str(binding["video_id"])),
                downstream_kind=AssetKind.MODEL,
                downstream_id=run.model_id,
                edge_type="derived_from",
            )
            continue
        _record_model_lineage_edge(
            session,
            run=run,
            upstream_kind=AssetKind.DATATABLE,
            upstream_id=uuid.UUID(str(binding["table_id"])),
            downstream_kind=AssetKind.MODEL,
            downstream_id=run.model_id,
            edge_type="derived_from",
            locator={"transaction_id": str(binding["transaction_id"])},
        )


def record_prediction_lineage(
    session: Session,
    run: ModelRun,
    *,
    output_datatable_id: uuid.UUID,
    output_transaction_id: uuid.UUID,
) -> None:
    _record_model_lineage_edge(
        session,
        run=run,
        upstream_kind=AssetKind.MODEL,
        upstream_id=run.model_id,
        downstream_kind=AssetKind.DATATABLE,
        downstream_id=output_datatable_id,
        edge_type="produces",
        downstream_locator={"transaction_id": str(output_transaction_id)},
    )
    for binding in run.input_bindings:
        if binding.get("role") not in {"prediction", "evaluation", "context"}:
            continue
        if binding.get("kind") == "video":
            _record_model_lineage_edge(
                session,
                run=run,
                upstream_kind=AssetKind.VIDEO,
                upstream_id=uuid.UUID(str(binding["video_id"])),
                downstream_kind=AssetKind.DATATABLE,
                downstream_id=output_datatable_id,
                edge_type="derived_from",
                downstream_locator={"transaction_id": str(output_transaction_id)},
            )
            continue
        _record_model_lineage_edge(
            session,
            run=run,
            upstream_kind=AssetKind.DATATABLE,
            upstream_id=uuid.UUID(str(binding["table_id"])),
            downstream_kind=AssetKind.DATATABLE,
            downstream_id=output_datatable_id,
            edge_type="derived_from",
            locator={"transaction_id": str(binding["transaction_id"])},
            downstream_locator={"transaction_id": str(output_transaction_id)},
        )
