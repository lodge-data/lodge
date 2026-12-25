"""Destructive node-output purge route for managed-pipeline admin APIs."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlmodel import col, delete, select

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.api.managed_pipelines.helpers import _load_definition_project
from backend.core.auth.base import AuthUser
from backend.core.db.owner_operations import drop_asset_table
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import is_main_owned, main_owned_clause

logger = logging.getLogger(__name__)

router = APIRouter()


def _coerce_uuid_or_none(raw: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(raw))
    except (TypeError, ValueError):
        return None


@router.post("/definitions/{definition_id}/nodes/{node_key}/purge-outputs")
async def purge_node_outputs(
    definition_id: uuid.UUID,
    node_key: str,
    request: Request,
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> dict:
    """Delete the document, file, and datatable assets a pipeline node produced
    across all of its runs, drop their chunks/vectors/projections, and clear the
    node's output_asset references so re-runs and the UI start clean.

    Destructive cleanup for any node. Scoped to the node's own outputs within
    this project; it never touches the node, its definition, or run history.
    """

    from backend.api.search import delete_document_chunk_vectors
    from backend.core.ops.audit_log import record_event
    from backend.core.security.sql_safety import is_valid_data_table_name
    from backend.models.documents.documents import Document, DocumentChunk
    from backend.models.file_asset import FileAsset
    from backend.models.pipelines.runs import ManagedPipelineRunNode
    from backend.models.tables.data_tables import DataTable
    from backend.modules.assets.types import AssetKind

    with get_session() as session:
        project, _definition = _load_definition_project(session, definition_id, user)
        run_nodes = list(
            session.exec(
                select(ManagedPipelineRunNode).where(
                    col(ManagedPipelineRunNode.definition_id) == definition_id,
                    col(ManagedPipelineRunNode.node_key) == node_key,
                )
            ).all()
        )

        doc_ids: set[uuid.UUID] = set()
        file_ids: set[uuid.UUID] = set()
        table_ids: set[uuid.UUID] = set()
        for run_node in run_nodes:
            for asset in run_node.output_assets or []:
                if not isinstance(asset, dict):
                    continue
                asset_id = _coerce_uuid_or_none(asset.get("asset_id"))
                if asset_id is None:
                    continue
                kind = asset.get("asset_kind")
                if kind == AssetKind.DOCUMENT.value:
                    doc_ids.add(asset_id)
                elif kind == AssetKind.FILE.value:
                    file_ids.add(asset_id)
                elif kind == AssetKind.DATATABLE.value:
                    table_ids.add(asset_id)

        # Also collect documents this node created that were never registered in
        # output_assets -- e.g. a run that failed mid-materialization leaves
        # orphan documents the run never recorded. Match them by their
        # managed-pipeline provenance metadata so the purge still cleans them up.
        # ``extra_metadata`` is the JSONB ``metadata`` column; typed Optional[dict]
        # at the model level, so mypy can't see the SQLAlchemy ``->>`` subscript.
        metadata_col: Any = Document.extra_metadata
        doc_ids |= set(
            session.scalars(
                select(Document.id).where(
                    col(Document.project_id) == project.id,
                    metadata_col["managed_pipeline_definition_id"].astext == str(definition_id),
                    metadata_col["managed_pipeline_node_key"].astext == node_key,
                )
            ).all()
        )

        # Re-scope every id to this project before deleting, so a stale or
        # cross-project asset id in a manifest can never delete another
        # project's data.
        def _project_scoped_ids(model: Any, ids: set[uuid.UUID]) -> set[uuid.UUID]:
            if not ids:
                return set()
            return set(
                session.scalars(
                    select(model.id).where(
                        col(model.id).in_(ids),
                        col(model.project_id) == project.id,
                    )
                ).all()
            )

        doc_ids = _project_scoped_ids(Document, doc_ids)
        file_ids = _project_scoped_ids(FileAsset, file_ids)
        tables = (
            list(
                session.exec(
                    select(DataTable).where(
                        col(DataTable.id).in_(table_ids),
                        col(DataTable.project_id) == project.id,
                    )
                ).all()
            )
            if table_ids
            else []
        )

        if current_project_branch_id() is not None:
            # This route hard-deletes rows, which a branch may never do to a
            # Main-owned asset: the DataTable delete raised at flush while the
            # Core-level document/file deletes were silently narrowed to the
            # branch, so an operator saw a "purged" response that had left the
            # Main outputs in place. Purging outputs a branch produced itself
            # still works; anything Main owns has to be purged from Main.
            def _main_owned_ids(model: Any, ids: set[uuid.UUID]) -> int:
                if not ids:
                    return 0
                return len(
                    session.scalars(
                        select(model.id).where(
                            col(model.id).in_(ids),
                            main_owned_clause(model),
                        )
                    ).all()
                )

            main_owned = (
                _main_owned_ids(Document, doc_ids)
                + _main_owned_ids(FileAsset, file_ids)
                + sum(1 for table in tables if is_main_owned(table))
            )
            if main_owned:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"{main_owned} of this node's outputs are owned by Main. A "
                        "project branch cannot delete Main assets; switch to Main to "
                        "purge them."
                    ),
                )

        chunk_ids: list[str] = []
        if doc_ids:
            chunk_ids = [
                str(cid)
                for cid in session.scalars(
                    select(DocumentChunk.id).where(col(DocumentChunk.document_id).in_(doc_ids))
                ).all()
            ]

        for table in tables:
            # The database deletion queues reference-checked storage cleanup
            # atomically; no shared object is removed before this commit.
            if is_valid_data_table_name(table.pg_table_name):
                drop_asset_table(session, table.pg_table_name)
            session.delete(table)
        deleted_table_ids = {table.id for table in tables}

        if doc_ids:
            session.exec(delete(DocumentChunk).where(col(DocumentChunk.document_id).in_(doc_ids)))
            session.exec(delete(Document).where(col(Document.id).in_(doc_ids)))
        if file_ids:
            session.exec(delete(FileAsset).where(col(FileAsset.id).in_(file_ids)))

        # Drop the purged asset references from every run node so the UI and
        # re-run input resolution don't point at deleted assets.
        deleted = doc_ids | file_ids | deleted_table_ids
        for run_node in run_nodes:
            current = run_node.output_assets or []
            kept = [
                asset
                for asset in current
                if not (
                    isinstance(asset, dict)
                    and _coerce_uuid_or_none(asset.get("asset_id")) in deleted
                )
            ]
            if len(kept) != len(current):
                run_node.output_assets = kept
                session.add(run_node)

        session.commit()
        project_id = project.id

    vectors_deleted = 0
    if chunk_ids:
        try:
            vectors_deleted = await delete_document_chunk_vectors(chunk_ids)
        except Exception:
            logger.exception("Vector cleanup failed for node %s/%s", definition_id, node_key)

    # The deletions above already committed; never let an audit-write failure
    # turn a completed destructive purge into a 500. Log loudly instead so the
    # missing audit row is still discoverable.
    try:
        with get_session() as session:
            record_event(
                session=session,
                event_type="managed_pipeline.node.purge_outputs",
                actor=user,
                target_type="managed_pipeline_node",
                target_id=f"{definition_id}:{node_key}",
                ip_address=request.client.host if request.client else None,
                user_agent=request.headers.get("user-agent"),
                details={
                    "project_id": str(project_id),
                    "definition_id": str(definition_id),
                    "node_key": node_key,
                    "documents_deleted": len(doc_ids),
                    "files_deleted": len(file_ids),
                    "datatables_deleted": len(deleted_table_ids),
                    "chunks_deleted": len(chunk_ids),
                    "vectors_deleted": vectors_deleted,
                },
            )
    except Exception:
        logger.exception(
            "Audit-log write failed after purging outputs for node %s/%s",
            definition_id,
            node_key,
        )

    logger.warning(
        "Purged outputs for node %s/%s: %d docs, %d files, %d tables, %d vectors",
        definition_id,
        node_key,
        len(doc_ids),
        len(file_ids),
        len(deleted_table_ids),
        vectors_deleted,
    )
    return {
        "documents_deleted": len(doc_ids),
        "files_deleted": len(file_ids),
        "datatables_deleted": len(deleted_table_ids),
        "chunks_deleted": len(chunk_ids),
        "vectors_deleted": vectors_deleted,
    }
