"""Connector data purge routes."""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, Request

from backend.api.auth import get_current_user
from backend.api.connectors.schemas import ConnectorPurgeDataRequest
from backend.api.deps import (
    get_session,
    get_visible_or_404,
    verify_project_access,
    verify_project_capability,
)
from backend.core.auth.base import AuthUser
from backend.core.db.owner_operations import drop_asset_table
from backend.core.ops.audit_log import record_event
from backend.models.connectors.configs import ConnectorConfig

router = APIRouter()
logger = logging.getLogger(__name__)


@router.post("/{connector_id}/purge-data")
async def purge_connector_data(
    request: Request,
    connector_id: uuid.UUID,
    body: ConnectorPurgeDataRequest | None = None,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Delete all documents, chunks, vectors, and data tables synced by
    this connector. Does not delete the connector itself. Intended as a
    destructive cleanup action: the next run of a pipeline that uses this
    connection loads its data fresh.

    Legacy rows with connector_config_id=NULL (ingested before the
    linkage column existed) are NOT touched by this action.
    """
    from sqlalchemy import delete as sa_delete
    from sqlmodel import col, select

    from backend.api.search import delete_document_chunk_vectors
    from backend.core.ontology.purge.core import (
        ConnectorOntologyPurgeStats,
        purge_connector_ontology,
    )
    from backend.core.security.sql_safety import is_valid_data_table_name
    from backend.models.connectors.stream_states import ConnectorStreamState
    from backend.models.documents.documents import Document, DocumentChunk
    from backend.models.tables.data_tables import DataTable
    from backend.models.workspaces.network import NetworkWorkspace
    from backend.models.workspaces.network_mappings import NetworkMapping

    options = body or ConnectorPurgeDataRequest()
    dry_run = options.dry_run

    with get_session() as session:
        connector = get_visible_or_404(
            session, ConnectorConfig, connector_id, detail="Connector not found"
        )
        verify_project_access(session, connector.project_id, user, capability="connector.read")
        if not dry_run:
            # Purging deletes the documents and tables the connector synced,
            # which is a content write however connectors themselves are gated.
            verify_project_capability(session, connector.project_id, user, "asset.write.content")
        project_id = connector.project_id
        connector_type = connector.connector_type

        # Collect document + chunk ids first so we can hand them to the
        # vector store before deleting the SQL rows.
        doc_ids: list[uuid.UUID] = list(
            session.exec(
                select(Document.id).where(col(Document.connector_config_id) == connector_id)
            ).all()
        )
        chunk_uuid_ids: list[uuid.UUID] = []
        chunk_ids: list[str] = []
        if doc_ids:
            chunk_uuid_ids = list(
                session.exec(
                    select(DocumentChunk.id).where(col(DocumentChunk.document_id).in_(doc_ids))
                ).all()
            )
            chunk_ids = [str(cid) for cid in chunk_uuid_ids]

        tables = session.exec(
            select(DataTable).where(col(DataTable.connector_config_id) == connector_id)
        ).all()
        table_count = len(tables)
        stream_state_count = len(
            session.exec(
                select(ConnectorStreamState).where(
                    col(ConnectorStreamState.connector_id) == connector_id
                )
            ).all()
        )

        # OpenAlex (and any future connector that builds networks from
        # synced DataTables) leaves NetworkMapping + NetworkWorkspace
        # rows referencing those tables. Both FKs were declared without
        # ON DELETE CASCADE, so the per-table session.delete(t) below
        # raises ForeignKeyViolation if we don't clear dependents first.
        # Order: workspace -> mapping -> table.
        table_ids = [t.id for t in tables]
        mapping_ids: list[uuid.UUID] = []
        workspace_count = 0
        if table_ids:
            mapping_ids = list(
                session.scalars(
                    select(NetworkMapping.id).where(
                        col(NetworkMapping.node_table_id).in_(table_ids)
                        | col(NetworkMapping.edge_table_id).in_(table_ids)
                    )
                ).all()
            )
            if mapping_ids:
                workspace_count = len(
                    session.scalars(
                        select(NetworkWorkspace.id).where(
                            col(NetworkWorkspace.mapping_id).in_(mapping_ids)
                        )
                    ).all()
                )
                if not dry_run:
                    session.execute(
                        sa_delete(NetworkWorkspace).where(
                            col(NetworkWorkspace.mapping_id).in_(mapping_ids)
                        )
                    )
                    session.execute(
                        sa_delete(NetworkMapping).where(col(NetworkMapping.id).in_(mapping_ids))
                    )

        ontology_stats = ConnectorOntologyPurgeStats()
        if dry_run:
            ontology_stats = purge_connector_ontology(
                session,
                project_id=project_id,
                tenant_id=connector.tenant_id,
                document_ids=doc_ids,
                document_chunk_ids=chunk_uuid_ids,
                datatable_ids=table_ids,
                dry_run=True,
            )

        if not dry_run:
            ontology_stats = purge_connector_ontology(
                session,
                project_id=project_id,
                tenant_id=connector.tenant_id,
                document_ids=doc_ids,
                document_chunk_ids=chunk_uuid_ids,
                datatable_ids=table_ids,
                dry_run=False,
            )
            for t in tables:
                if is_valid_data_table_name(t.pg_table_name):
                    drop_asset_table(session, t.pg_table_name)
                session.delete(t)

            session.exec(
                sa_delete(ConnectorStreamState).where(
                    col(ConnectorStreamState.connector_id) == connector_id
                )
            )

            if doc_ids:
                session.exec(
                    sa_delete(DocumentChunk).where(col(DocumentChunk.document_id).in_(doc_ids))
                )
                session.exec(sa_delete(Document).where(col(Document.id).in_(doc_ids)))
            session.commit()

    # Vector store delete is async; run it outside the session block.
    vectors_deleted = 0
    if not dry_run and chunk_ids:
        try:
            vectors_deleted = await delete_document_chunk_vectors(chunk_ids)
        except Exception:
            logger.exception("Vector cleanup failed for connector %s", connector_id)

    event_type = "connector.data.purge_dry_run" if dry_run else "connector.data.purge"
    ontology_payload = ontology_stats.to_payload(dry_run=dry_run)
    with get_session() as session:
        record_event(
            session=session,
            event_type=event_type,
            actor=user,
            target_type="connector",
            target_id=str(connector_id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={
                "project_id": str(project_id),
                "connector_type": connector_type,
                "documents_deleted": 0 if dry_run else len(doc_ids),
                "chunks_deleted": 0 if dry_run else len(chunk_ids),
                "vectors_deleted": vectors_deleted,
                "tables_deleted": 0 if dry_run else table_count,
                "stream_states_deleted": 0 if dry_run else stream_state_count,
                "network_mappings_deleted": 0 if dry_run else len(mapping_ids),
                "network_workspaces_deleted": 0 if dry_run else workspace_count,
                "documents_to_delete": len(doc_ids),
                "chunks_to_delete": len(chunk_ids),
                "vectors_to_delete": len(chunk_ids),
                "tables_to_delete": table_count,
                "stream_states_to_delete": stream_state_count,
                "network_mappings_to_delete": len(mapping_ids),
                "network_workspaces_to_delete": workspace_count,
                **ontology_payload,
                "dry_run": dry_run,
            },
        )

    if dry_run:
        logger.info(
            "Previewed connector %s purge: %d docs, %d chunks, %d tables",
            connector_id,
            len(doc_ids),
            len(chunk_ids),
            table_count,
        )
    else:
        logger.warning(
            "Purged connector %s data: %d docs, %d chunks, %d vectors, %d tables",
            connector_id,
            len(doc_ids),
            len(chunk_ids),
            vectors_deleted,
            table_count,
        )
    return {
        "dry_run": dry_run,
        "documents_deleted": 0 if dry_run else len(doc_ids),
        "chunks_deleted": 0 if dry_run else len(chunk_ids),
        "vectors_deleted": vectors_deleted,
        "tables_deleted": 0 if dry_run else table_count,
        "stream_states_deleted": 0 if dry_run else stream_state_count,
        "network_mappings_deleted": 0 if dry_run else len(mapping_ids),
        "network_workspaces_deleted": 0 if dry_run else workspace_count,
        "documents_to_delete": len(doc_ids),
        "chunks_to_delete": len(chunk_ids),
        "vectors_to_delete": len(chunk_ids),
        "tables_to_delete": table_count,
        "stream_states_to_delete": stream_state_count,
        "network_mappings_to_delete": len(mapping_ids),
        "network_workspaces_to_delete": workspace_count,
        **ontology_payload,
    }
