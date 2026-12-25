"""Transform realtime materialization writeback."""

from __future__ import annotations

from fastapi import HTTPException, status

from backend.models.assets.provenance_operations import ORIGIN_HUMAN_AUTHORED
from backend.models.documents.collab_documents import CollabDocument
from backend.models.transforms import Transform, TransformKind, TransformUpdate
from backend.modules.assets import AssetKind
from backend.modules.provenance.mutation_gateway import record_asset_state_write


def _apply_transform_writeback(
    session,
    collab: CollabDocument,
    *,
    materialized_text: str,
) -> None:
    transform = session.get(Transform, collab.asset_id)
    if transform is None or transform.source_code == materialized_text:
        return

    try:
        update = TransformUpdate(source_code=materialized_text)
        if transform.kind == TransformKind.PYTHON.value:
            from backend.models.transforms import _validate_python_source

            _validate_python_source(update.source_code or "")
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    record_asset_state_write(
        session,
        target_kind=AssetKind.TRANSFORM,
        target_id=transform.id,
        project_id=transform.project_id,
        tenant_id=transform.tenant_id,
        actor_id=collab.updated_by,
        operation_type="realtime_checkpoint",
        tool_name="realtime.materialization",
        unit_key="asset:whole",
        locator={},
        origin_class=ORIGIN_HUMAN_AUTHORED,
        metadata_json={"collab_document_id": str(collab.id), "doc_key": collab.doc_key},
    )
    transform.source_code = update.source_code or ""
    transform.version = (transform.version or 1) + 1
    session.add(transform)
