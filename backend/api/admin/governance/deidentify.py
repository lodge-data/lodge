"""Admin-gated HIPAA de-identification endpoint.

``POST /api/admin/documents/{document_id}/deidentify`` — runs the
:func:`backend.modules.compliance.deidentify.deidentify_text`
pass over every chunk of a source document and creates a NEW
document with the de-identified chunks. The source document is
left untouched — Safe Harbor-compliant de-identification produces
a derivative work, not an in-place transformation, so the IRB
record can document both versions.

Admin-only because de-identification is a legal compliance
declaration. Flipping a document from "has PHI" to "de-identified
for research" without going through the operator's review
pipeline is the kind of thing that turns into an audit finding.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import select as sa_select
from sqlmodel import col

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import (
    assert_row_visible_to_caller,
    get_or_404,
    get_session,
    parse_actor,
)
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.models.documents.documents import Document, DocumentChunk, document_parent_tenant_id
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.compliance.deidentify import deidentify_text
from backend.modules.lineage import record_edge

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin", tags=["admin", "compliance"])


class DeidentifyResponse(BaseModel):
    source_document_id: uuid.UUID
    deidentified_document_id: uuid.UUID
    source_project_id: uuid.UUID | None
    chunk_count: int
    total_redactions: int
    redactions_by_category: dict[str, int]
    created_at: datetime


@router.post(
    "/documents/{document_id}/deidentify",
    response_model=DeidentifyResponse,
    status_code=status.HTTP_201_CREATED,
)
def deidentify_document(
    document_id: uuid.UUID,
    request: Request,
    admin: AuthUser = Depends(
        require_tenant_capability("tenant.governance.manage", read_tenant_records=True)
    ),
) -> DeidentifyResponse:
    """Produce a de-identified copy of ``document_id``.

    Creates a new ``Document`` row with title ``"[deidentified] <original>"``
    and copies over each chunk with the Safe Harbor pass applied.
    The source document is untouched.

    Emits an ``hipaa.deidentify`` hash-chained audit event with
    the per-category redaction counts so the transformation is
    documented for IRB review. The audit event is a compliance
    artifact — a corrupted write here would leave the
    de-identified copy with no institutional record of the
    transformation, so commit ordering writes the copy FIRST
    then records (fail-open on audit, like the FERPA
    disclosure log).
    """
    with get_session() as session:
        source = get_or_404(session, Document, document_id, detail="Document not found")
        # Tenant confinement before anything else is revealed: a document in
        # another tenant, or one with no project, reads as missing to a tenant
        # caller. RLS also enforces this; the route must not rely on it.
        owner = session.get(Project, source.project_id) if source.project_id else None
        assert_row_visible_to_caller(
            admin, owner.tenant_id if owner else None, detail="Document not found"
        )
        if source.project_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Document has no project — cannot de-identify orphans",
            )
        # Verify project exists + load chunk rows before creating
        # the derivative so a missing-chunks path doesn't leave a
        # half-materialized copy.
        project = session.get(Project, source.project_id)
        if project is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Source project not found",
            )
        stmt = (
            sa_select(DocumentChunk)
            .where(col(DocumentChunk.document_id) == document_id)
            .order_by(col(DocumentChunk.chunk_index))
        )
        source_chunks = list(session.execute(stmt).scalars().all())

        # Run the pass + accumulate category counts across all
        # chunks into one report payload.
        totals: dict[str, int] = {}
        deidentified_chunks: list[tuple[int, str, int]] = []
        for chunk in source_chunks:
            redacted_text, report = deidentify_text(chunk.content)
            for category, count in report.counts.items():
                totals[category] = totals.get(category, 0) + count
            deidentified_chunks.append((chunk.chunk_index, redacted_text, chunk.token_count))

        # Audit event FIRST, before the derivative commits. The
        # derivative is itself a compliance artifact; a derivative
        # that exists in the DB with no corresponding audit row
        # is an IRB disclosure gap (the institution cannot prove
        # when, by whom, or with what parameters the transform
        # ran). Ordering audit-first means: if audit fails, no
        # derivative ever lands. The worst-case failure mode is
        # an orphan audit row claiming "admin X de-identified
        # document Y to Z" where Z doesn't exist — which is
        # harmless from a compliance POV (the audit documents an
        # attempted operation).
        new_doc_id = uuid.uuid4()
        record_event(
            session=session,
            event_type="hipaa.deidentify",
            actor=admin,
            target_type="document",
            target_id=str(new_doc_id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={
                "source_document_id": str(document_id),
                "source_project_id": str(source.project_id),
                "chunk_count": len(deidentified_chunks),
                "total_redactions": sum(totals.values()),
                "redactions_by_category": totals,
            },
            required=True,
        )

        # Create derivative document with a queryable FK back to
        # its source so lineage is reconstructable from SQL
        # without a JSON scan of audit_log.
        new_doc = Document(
            id=new_doc_id,
            tenant_id=document_parent_tenant_id(session, source),
            project_id=source.project_id,
            title=f"[deidentified] {source.title}",
            source_path=f"{source.source_path}#deidentified",
            source_document_id=source.id,
            mime_type=source.mime_type,
            kind=source.kind,
            processing_status="complete",
            chunk_count=len(deidentified_chunks),
        )
        session.add(new_doc)
        session.flush()

        for chunk_index, content, token_count in deidentified_chunks:
            session.add(
                DocumentChunk(
                    id=uuid.uuid4(),
                    document_id=new_doc.id,
                    chunk_index=chunk_index,
                    content=content,
                    token_count=token_count,
                    tenant_id=document_parent_tenant_id(session, new_doc),
                )
            )
        # Lineage edge: source Document → derivative Document.
        # Without this, the lineage DAG misses every "deidentified
        # copy of X" relationship — researchers tracing back from a
        # de-identified file's downstream uses would lose the link
        # to the original PHI-bearing source.
        #
        # The ``source_document_id`` FK on the new row already lets a
        # SQL query reconstruct the parent, but the lineage API
        # /core/lineage walks asset_edges; without an edge here, the
        # API and the SQL view disagree.
        record_edge(
            session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=document_id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=new_doc.id,
            edge_type="deidentified_from",
            created_by=parse_actor(admin),
            tenant_id=project.tenant_id,
            edge_metadata={
                "total_redactions": sum(totals.values()),
                "redactions_by_category": totals,
            },
        )
        session.commit()
        session.refresh(new_doc)

        return DeidentifyResponse(
            source_document_id=document_id,
            deidentified_document_id=new_doc.id,
            source_project_id=source.project_id,
            chunk_count=len(deidentified_chunks),
            total_redactions=sum(totals.values()),
            redactions_by_category=totals,
            created_at=new_doc.created_at if new_doc.created_at else datetime.now(timezone.utc),
        )
