"""Retain the assets and document units counted by a pipeline corpus summary."""

from sqlmodel import col, select

from backend.core.agent.pipeline_read_evidence import current_evidence, record_sources
from backend.core.auth.base import AuthUser
from backend.core.tables.access.pinned_selection import open_pinned_selection
from backend.models.access.users import User
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.knowledge.entities import Entity
from backend.models.tables.data_tables import DataTable


def _record(session, project, query, kind, properties, *, units=False):
    rows = session.execute(query.execution_options(yield_per=500))
    batch = []
    try:
        for row in rows:
            source = {"asset_kind": kind, "asset_id": str(row[0]), "properties": properties}
            if units:
                source["document_units"] = [{"kind": "chunk", "id": str(row[1])}]
            batch.append(source)
            if len(batch) == 500:
                record_sources(session, project, batch)
                batch = []
        record_sources(session, project, batch)
    finally:
        rows.close()


def record_profile_sources(session, project):
    state = current_evidence()
    if state is None:
        return
    account = session.get(User, state.actor)
    if account is None or not account.is_active:
        raise PermissionError("The corpus reader is unavailable")
    document_filter = (
        Document.project_id == project,
        col(Document.deleted_at).is_(None),
        col(Document.archived_at).is_(None),
    )
    _record(
        session,
        project,
        select(Document.id).where(*document_filter),
        "document",
        ["title", "mime_type", "processing_status"],
    )
    _record(
        session,
        project,
        select(DocumentChunk.document_id, DocumentChunk.id)
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(*document_filter),
        "document",
        [],
        units=True,
    )
    for kind, model, fields in (
        ("entity", Entity, ["entity_type"]),
        ("document_workspace", DocumentWorkspace, []),
    ):
        _record(
            session,
            project,
            select(model.id).where(model.project_id == project, col(model.archived_at).is_(None)),
            kind,
            fields,
        )
    caller = AuthUser(
        user_id=str(account.id),
        email=account.email,
        display_name=account.display_name,
        tenant_id=account.tenant_id,
        is_admin=account.is_admin,
    )
    tables = session.scalars(
        select(DataTable)
        .where(DataTable.project_id == project, col(DataTable.archived_at).is_(None))
        .execution_options(yield_per=100)
    )
    try:
        for table in tables:
            record_sources(
                session,
                project,
                [
                    {
                        "asset_kind": "datatable",
                        "asset_id": str(table.id),
                        "properties": ["row_count"],
                    }
                ],
            )
            with open_pinned_selection(
                session, table, caller, transaction_id=table.live_transaction_id, columns=[]
            ) as rows:
                for _ in rows:
                    pass
    finally:
        tables.close()
