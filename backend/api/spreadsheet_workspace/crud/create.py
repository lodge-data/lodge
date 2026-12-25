"""Create route for spreadsheet workspaces."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_document_consent_active,
    verify_project_access,
    verify_project_export_controls,
)
from backend.api.documents import verify_document_access
from backend.api.spreadsheet_workspace.helpers import (
    _VALID_DATA_SOURCE_KINDS,
    _assert_state_json_size,
    _read_spreadsheet_workspace,
    _seed_state_from_datatable,
    _seed_state_from_document,
)
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.spreadsheets.workbook import blank_workbook_state
from backend.models.documents.documents import Document
from backend.models.tables.data_tables import DataTable
from backend.models.tables.spreadsheets import (
    SpreadsheetWorkspace,
    SpreadsheetWorkspaceCreate,
    SpreadsheetWorkspaceRead,
)
from backend.modules.assets import AssetKind
from backend.modules.assets.lifecycle_events import publish_asset_created
from backend.modules.lineage import record_edge

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post(
    "",
    response_model=SpreadsheetWorkspaceRead,
    status_code=status.HTTP_201_CREATED,
)
def create_spreadsheet_workspace(
    body: SpreadsheetWorkspaceCreate,
    user: AuthUser = Depends(get_current_user),
) -> SpreadsheetWorkspaceRead:
    if body.data_source_kind not in _VALID_DATA_SOURCE_KINDS:
        raise HTTPException(
            status_code=422,
            detail=(f"data_source_kind must be one of {sorted(_VALID_DATA_SOURCE_KINDS)}"),
        )
    with get_session() as s:
        project = verify_project_access(s, body.project_id, user, capability="asset.read.content")
        verify_project_export_controls(
            s,
            body.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        actor_id = parse_actor(user)

        seed_state: dict[str, Any] = blank_workbook_state(body.name.strip())
        source_doc: Document | None = None
        # The bound table version the seeded state holds; materialize refuses
        # once the table moves past it.
        seeded_transaction_id: uuid.UUID | None = None
        if body.data_source_kind == "datatable":
            if body.data_source_id is None:
                raise HTTPException(
                    status_code=422,
                    detail="data_source_id is required when data_source_kind is 'datatable'",
                )
            if body.source_document_id is not None:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "source_document_id must be omitted when data_source_kind is 'datatable'"
                    ),
                )
            dt = visible_scoped_row_or_none(s, DataTable, body.data_source_id)
            if dt is None or dt.project_id != body.project_id:
                # Cross-project lookup yields 404 not 403 to match
                # the rest of the workspace family.
                raise HTTPException(status_code=404, detail="DataTable not found")
            from backend.core.tables.duckdb import BlobUnavailableError

            seeded_transaction_id = dt.live_transaction_id
            try:
                seed_state = _seed_state_from_datatable(s, dt)
                # ``__row_id`` plumbing inflates seeded
                # state_json by ~36 bytes per row; a 10k-row source
                # at the seed cap adds 360 KB plus column data. The
                # PATCH surface already enforces this cap; the seed
                # surface gates against the same ceiling so a
                # too-large seed fails fast before we commit it.
                _assert_state_json_size(seed_state)
            except BlobUnavailableError as exc:
                # Object storage / parquet read failure during seed.
                # Surfacing as 502 lets the frontend show a real
                # error instead of producing a "successful" empty
                # spreadsheet. The user can retry once the source
                # is reachable, or click Sync from source on a
                # later open.
                logger.exception(
                    "Failed seeding spreadsheet from datatable %s: %s",
                    dt.id,
                    exc,
                )
                raise HTTPException(
                    status_code=502,
                    detail=(
                        f"Couldn't read source DataTable '{dt.display_name}': "
                        f"{exc}. Try again - the create was rolled back."
                    ),
                ) from exc
        elif body.data_source_kind == "document":
            if body.source_document_id is None:
                raise HTTPException(
                    status_code=422,
                    detail="source_document_id is required when data_source_kind is 'document'",
                )
            if body.data_source_id is not None:
                raise HTTPException(
                    status_code=422,
                    detail="data_source_id must be omitted when data_source_kind is 'document'",
                )
            source_doc = s.get(Document, body.source_document_id)
            if source_doc is None or source_doc.project_id != body.project_id:
                raise HTTPException(status_code=404, detail="Source document not found")
            verify_document_access(source_doc, user, s)
            verify_document_consent_active(s, source_doc.id)
            verify_project_export_controls(
                s,
                body.project_id,
                user,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
            seed_state = _seed_state_from_document(source_doc)
        elif body.data_source_id is not None or body.source_document_id is not None:
            raise HTTPException(
                status_code=422,
                detail=(
                    "data_source_id and source_document_id must be omitted "
                    "when data_source_kind is 'blank'"
                ),
            )

        row = SpreadsheetWorkspace(
            project_id=body.project_id,
            tenant_id=project.tenant_id,
            name=body.name.strip(),
            description=(body.description or "").strip() or None,
            data_source_kind=body.data_source_kind,
            data_source_id=body.data_source_id,
            source_document_id=body.source_document_id,
            seeded_transaction_id=seeded_transaction_id,
            state_json=seed_state,
        )
        s.add(row)
        s.flush()
        publish_asset_created(
            s,
            asset_kind=AssetKind.SPREADSHEET_WORKSPACE,
            asset_id=row.id,
            project_id=row.project_id,
            tenant_id=project.tenant_id,
            actor_id=actor_id,
            payload={
                "name": row.name,
                "data_source_kind": row.data_source_kind,
                "data_source_id": str(row.data_source_id) if row.data_source_id else None,
                "source_document_id": (
                    str(row.source_document_id) if row.source_document_id else None
                ),
            },
        )

        # Source-bound spreadsheets must be traceable at creation
        # time. Write the binding edge in the same transaction as
        # the workspace so callers never receive a successful
        # source-backed spreadsheet with missing lineage.
        if body.data_source_kind == "datatable" and body.data_source_id is not None:
            record_edge(
                s,
                upstream_kind=AssetKind.DATATABLE,
                upstream_id=body.data_source_id,
                downstream_kind=AssetKind.SPREADSHEET_WORKSPACE,
                downstream_id=row.id,
                edge_type="derived_from",
                tenant_id=project.tenant_id,
                created_by=actor_id,
            )
        elif body.data_source_kind == "document" and source_doc is not None:
            record_edge(
                s,
                upstream_kind=AssetKind.DOCUMENT,
                upstream_id=source_doc.id,
                downstream_kind=AssetKind.SPREADSHEET_WORKSPACE,
                downstream_id=row.id,
                edge_type="edited_from",
                edge_metadata={"mode": "source_workbook_workspace"},
                tenant_id=project.tenant_id,
                created_by=actor_id,
            )

        s.commit()
        s.refresh(row)
        return _read_spreadsheet_workspace(row)


__all__ = ["create_spreadsheet_workspace", "router"]
