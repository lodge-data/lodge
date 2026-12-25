"""What a data table was derived from.

A table built outside Lodge from other sources (a plan drawing digitized into
polygons, a public dataset clipped to a study area, a register compiled from
documents) has no producer Lodge recorded. These routes let its editor name the
files, document pages and tables it was made from, and how, so the lineage of
every value mapped from the table reaches those original sources.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, model_validator
from sqlmodel import Session

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.tables.ingestion.branching import visible_table_or_none
from backend.models.assets.edges import EMITTER_KIND_USER_DIRECT, AssetEdge, EmitterEnvelope
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge, upstream_of
from backend.modules.permissions.data_access.record_admission import hidden_ids

router = APIRouter()

DERIVED_FROM = "derived_from"
TOOL_NAME = "table_derivation"


class TableDerivationSource(BaseModel):
    kind: Literal["file", "document", "datatable"]
    id: uuid.UUID
    page_number: int | None = Field(
        default=None,
        ge=1,
        description="The 1-based document page the table was taken from. Documents only.",
    )

    @model_validator(mode="after")
    def _page_only_for_documents(self) -> TableDerivationSource:
        if self.page_number is not None and self.kind != "document":
            raise ValueError("page_number applies only to a document source")
        return self


class TableDerivationCreate(BaseModel):
    sources: list[TableDerivationSource] = Field(min_length=1, max_length=50)
    method: str = Field(
        min_length=1,
        max_length=4000,
        description="How the table was made from its sources, in plain words.",
    )


class TableDerivationSourceOut(BaseModel):
    edge_id: uuid.UUID
    kind: str
    id: uuid.UUID
    page_number: int | None
    method: str | None


class TableDerivationOut(BaseModel):
    table_id: uuid.UUID
    sources: list[TableDerivationSourceOut]
    withheld_count: int = Field(
        description="Sources recorded on the table that the caller may not read."
    )


def _table_or_404(session: Session, table_id: uuid.UUID) -> DataTable:
    table = visible_table_or_none(session, table_id)
    if table is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Table not found")
    return table


def _source_out(edge: AssetEdge) -> TableDerivationSourceOut:
    page = (edge.locator or {}).get("page_number")
    method = (edge.edge_metadata or {}).get("method")
    return TableDerivationSourceOut(
        edge_id=edge.id,
        kind=edge.upstream_kind,
        id=edge.upstream_id,
        page_number=page if isinstance(page, int) else None,
        method=method if isinstance(method, str) else None,
    )


def _derivation(session: Session, table: DataTable) -> TableDerivationOut:
    edges = [
        edge
        for edge in upstream_of(
            session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=table.id,
            tenant_id=table.tenant_id,
        )
        if edge.edge_type == DERIVED_FROM
    ]
    ids_by_kind: dict[str, list[uuid.UUID]] = defaultdict(list)
    for edge in edges:
        ids_by_kind[edge.upstream_kind].append(edge.upstream_id)
    hidden = {
        (kind, asset_id)
        for kind, ids in ids_by_kind.items()
        for asset_id in hidden_ids(session, table.project_id, AssetKind(kind), ids)
    }
    readable = [edge for edge in edges if (edge.upstream_kind, edge.upstream_id) not in hidden]
    return TableDerivationOut(
        table_id=table.id,
        sources=[_source_out(edge) for edge in readable],
        withheld_count=len(edges) - len(readable),
    )


@router.get("/{table_id}/derived-from", response_model=TableDerivationOut)
def get_table_derivation(
    table_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> TableDerivationOut:
    """The files, document pages and tables this table was derived from."""

    with get_session() as session:
        table = _table_or_404(session, table_id)
        verify_asset_capability(
            session,
            project_id=table.project_id,
            asset_kind=AssetKind.DATATABLE,
            asset_id=table.id,
            user=user,
            required_capability="asset.read.metadata",
            detail="Table not found",
        )
        verify_project_export_controls(
            session,
            table.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        return _derivation(session, table)


@router.post(
    "/{table_id}/derived-from",
    response_model=TableDerivationOut,
    status_code=status.HTTP_201_CREATED,
)
def record_table_derivation(
    table_id: uuid.UUID,
    body: TableDerivationCreate,
    user: AuthUser = Depends(get_current_user),
) -> TableDerivationOut:
    """Record the sources a table was made from and how.

    Each source must be a file, document or table in the table's project that
    the caller may read. Recording the same source again is a no-op, so the
    first method stated for it stands. Sources are recorded on Main: a table's
    origin does not differ between branches.
    """

    actor_id = parse_actor(user)
    # The same source named twice in one call is recorded once.
    sources = list({(s.kind, s.id, s.page_number): s for s in body.sources}.values())
    with get_session() as session:
        if current_project_branch_id() is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Record a table's sources on Main, not on a branch.",
            )
        table = _table_or_404(session, table_id)
        verify_asset_capability(
            session,
            project_id=table.project_id,
            asset_kind=AssetKind.DATATABLE,
            asset_id=table.id,
            user=user,
            required_capability="asset.write.content",
            detail="Table not found",
        )
        verify_project_irb_active(
            session,
            table.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            table.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        for source in sources:
            if source.kind == AssetKind.DATATABLE.value and source.id == table.id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="A table cannot be derived from itself.",
                )
            verify_asset_capability(
                session,
                project_id=table.project_id,
                asset_kind=AssetKind(source.kind),
                asset_id=source.id,
                user=user,
                required_capability="asset.read.metadata",
                detail=f"Source {source.kind} {source.id} not found in this project",
            )
        for source in sources:
            record_edge(
                session,
                upstream_kind=AssetKind(source.kind),
                upstream_id=source.id,
                downstream_kind=AssetKind.DATATABLE,
                downstream_id=table.id,
                edge_type=DERIVED_FROM,
                edge_metadata={"method": body.method},
                tenant_id=table.tenant_id,
                locator=(
                    {"page_number": source.page_number} if source.page_number is not None else None
                ),
                emitter=EmitterEnvelope(
                    emitter_kind=EMITTER_KIND_USER_DIRECT,
                    user_id=actor_id,
                    tool_name=TOOL_NAME,
                ),
            )
        session.commit()
        return _derivation(session, table)
