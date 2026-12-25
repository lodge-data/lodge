"""Document workspace realtime materialization writeback."""

from __future__ import annotations

from typing import Any

from backend.api.realtime_materialization.json_helpers import _is_blocknote_materialization
from backend.models.assets.edges import (
    EMITTER_KIND_SYSTEM,
    EMITTER_KIND_USER_DIRECT,
    EmitterEnvelope,
)
from backend.models.assets.provenance_operations import ORIGIN_HUMAN_AUTHORED
from backend.models.documents.collab_documents import CollabDocument
from backend.models.documents.workspaces import DocumentWorkspace
from backend.modules.assets import AssetKind
from backend.modules.provenance.mutation_gateway import (
    UnitCoverageWrite,
    create_provenance_operation,
    document_text_units,
    replace_current_unit_provenance,
)


def _apply_document_writeback(
    session,
    collab: CollabDocument,
    *,
    materialized_text: str | None,
    materialized_json: dict[str, Any] | None,
) -> None:
    workspace = session.get(DocumentWorkspace, collab.asset_id)
    if workspace is None:
        return

    operation = create_provenance_operation(
        session,
        target_kind=AssetKind.DOCUMENT_WORKSPACE,
        target_id=workspace.id,
        project_id=workspace.project_id,
        operation_type="realtime_checkpoint",
        origin_class=ORIGIN_HUMAN_AUTHORED,
        emitter=EmitterEnvelope(
            emitter_kind=EMITTER_KIND_USER_DIRECT if collab.updated_by else EMITTER_KIND_SYSTEM,
            user_id=collab.updated_by,
            tool_name="realtime.materialization",
        ),
        tenant_id=workspace.tenant_id,
        metadata_json={"collab_document_id": str(collab.id), "doc_key": collab.doc_key},
    )
    if materialized_text is not None:
        workspace.materialized_text = materialized_text
    if materialized_json is not None:
        workspace.legacy_blocknote_json = materialized_json
        if _is_blocknote_materialization(materialized_json):
            workspace.content_format = "blocknote_json"
    session.add(workspace)
    units: list[UnitCoverageWrite]
    if materialized_text is not None:
        units = document_text_units(materialized_text)
    else:
        units = [
            UnitCoverageWrite(
                unit_key="document:legacy_json",
                locator={},
            )
        ]
    replace_current_unit_provenance(session, operation=operation, units=units)
