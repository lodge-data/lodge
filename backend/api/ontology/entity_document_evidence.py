"""Write a property value backed by a quoted passage of a document page.

The value goes through the same governed profile write as
``PATCH /entities/{id}/profile`` (capability, record and property gates, type
checks, the flat-versus-dated rule, branch forking). In the same transaction the
cited quote is verified on the cited page; a quote that is not there writes
nothing. A verified quote is recorded twice, from one verification: as the
property's provenance (source kind ``document``, with page, chunk, offsets, the
quote and the verification result) and as a ``quotes_from`` citation from the
document to the property.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.api.documents.common import record_document_read_disclosure, verify_document_access
from backend.api.ontology.entity_profile_writes import (
    EntityProfileUpdate,
    apply_entity_profile_update,
)
from backend.api.response_docs import OpenResponse, documented
from backend.core.auth.base import AuthUser
from backend.core.auth.scopes import require_scopes
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.assets.edges import EMITTER_KIND_USER_DIRECT, EmitterEnvelope
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.modules.assets import AssetKind
from backend.modules.document_citations.access import CONTENT_CAPABILITY, citable_document
from backend.modules.document_citations.property_evidence import (
    EvidenceRejected,
    PropertyDocumentEvidence,
    verify_property_evidence,
)
from backend.modules.document_citations.verification import MAX_QUOTE_CHARS, CitationInputError
from backend.modules.lineage.service import CitationSource, record_citations
from backend.modules.lineage.service.types import CITATION_EDGE_TYPE_QUOTES_FROM
from backend.modules.ontology.property_writes.write_plan import dated_entries
from backend.modules.permissions.access_changes.service import deliver_audits

router = APIRouter(prefix="/entities", tags=["ontology", "entities"])

_TOOL_NAME = "assert_entity_property_from_document"


class EntityPropertyDocumentEvidence(BaseModel):
    value: Any = Field(
        description=(
            "The value the document states. A flat value, or for a property that changes "
            'over time one dated value: {"value": ..., "valid_from": "...", "valid_to": "..."}.'
        )
    )
    document_id: uuid.UUID = Field(
        description="The document the value is read from, in the entity's project."
    )
    page_number: int = Field(ge=1, description="The 1-based page the quote is on.")
    quote: str = Field(
        min_length=1,
        max_length=MAX_QUOTE_CHARS,
        description="The exact words on that page that state the value.",
    )
    chunk_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "The chunk holding the quote, when known. Without it the chunk is found from "
            "the page elements the quote matched."
        ),
    )
    corrects: bool = Field(
        default=False,
        description=(
            "True when the new value fixes a mistake in a different value the entity "
            "holds. A fact that changed over time is written dated instead."
        ),
    )


class DocumentCitationRead(OpenResponse):
    document_id: uuid.UUID
    document_title: str
    page_number: int
    chunk_id: uuid.UUID | None
    quote: str
    verification: dict[str, Any]


class EntityPropertyEvidenceRecorded(OpenResponse):
    entity_id: uuid.UUID
    property_name: str
    citation: DocumentCitationRead
    stored: dict[str, Any] = Field(
        description="Where the value landed: a flat property or dated observations."
    )


@router.post(
    "/{entity_id}/properties/{property_name}/document-evidence",
    status_code=status.HTTP_201_CREATED,
    # Verifying a quote reads the page, so a key also needs the document read
    # scope verify-quote takes; without it the write would answer whether text
    # is on a page.
    dependencies=[Depends(require_scopes("write:entities", "read:documents"))],
    response_model=documented(EntityPropertyEvidenceRecorded),
)
def assert_entity_property_from_document(
    entity_id: uuid.UUID,
    property_name: str,
    body: EntityPropertyDocumentEvidence,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Write a property value with the document page and exact quote that state it.

    Use this when a value comes from a document: a limit in a permit, a figure in
    a report, a condition in an approval. The quote must appear on the cited page
    of the document (whitespace, quote marks, dashes and line-break hyphens are
    normalised; words, digits and case must match). A quote that is not on the
    page is refused with 422 and nothing is written; the response names the
    pages where it does occur, if any. Check a quote first with
    verify_document_quote when unsure.

    The value is written exactly as update_entity_profile writes it: the same
    permissions, type checks and the rule that a value which changed over time is
    written dated (`{"value": ..., "valid_from": ...}`), not flat. Set `corrects`
    when the new value fixes a mistake. The property's provenance then names the
    document, page, chunk and quote, which get_entity_property_provenance and the
    entity's citations return. The caller must be able to read the document's
    content. A document or entity the caller may not read answers 404.
    """

    name = property_name.strip()
    if not name or name.startswith("_"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="property_name must name a writable property",
        )
    value = _one_value(body.value)
    audits: list[str] = []
    with get_session() as session:
        entity = visible_scoped_row_or_none(session, Entity, entity_id)
        if entity is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Entity not found")
        verify_project_capability(session, entity.project_id, user, "ontology.data.write")
        document = _readable_document(session, body.document_id, entity, user)
        try:
            evidence = verify_property_evidence(
                session,
                document=document,
                page_number=body.page_number,
                quote=body.quote,
                chunk_id=body.chunk_id,
            )
        except CitationInputError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc
        except EvidenceRejected as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "message": f"The quote does not back this value: {exc}.",
                    "verification": exc.verification.as_dict(),
                },
            ) from exc
        # Verification reads page text, so it is disclosed like a page read.
        record_document_read_disclosure(
            session,
            document,
            user,
            request,
            asset_type="document_quote_verification",
            details={
                "page_number": evidence.page_number,
                "status": evidence.verification["status"],
            },
        )
        if isinstance(value, dict) and dated_entries(value):
            # A dated value keeps its evidence as text on the observation.
            value = {**value, "evidence": value.get("evidence") or evidence.citation_text()}
        payload = apply_entity_profile_update(
            entity.id,
            EntityProfileUpdate(
                properties={name: value}, corrects=[name] if body.corrects else None
            ),
            user,
            with_hints=False,
            session=session,
            deferred_audits=audits,
            property_sources={name: evidence.provenance_source()},
        )
        written = visible_scoped_row_or_none(session, Entity, entity.id) or entity
        _record_citation(session, written, name, evidence, user)
        session.commit()
        deliver_audits(session, audits)
        return {
            "entity_id": str(written.id),
            "property_name": name,
            "citation": evidence.as_citation(),
            "stored": payload.get("stored") or {},
        }


def _one_value(value: Any) -> Any:
    """``value``, refusing a list of dated values: one quote backs one value."""

    if isinstance(value, list) and dated_entries(value):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "One quote backs one value. Send one dated value per call, each with the "
                "page and quote that state it."
            ),
        )
    return value


def _readable_document(
    session: Any, document_id: uuid.UUID, entity: Entity, user: AuthUser
) -> Document:
    """The cited document, when it is citable in the entity's project and the
    caller may read its content; otherwise 404, as for a missing document."""

    document = citable_document(
        session, document_id, project_id=entity.project_id, tenant_id=entity.tenant_id
    )
    if document is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    verify_document_access(document, user, session, required_capability=CONTENT_CAPABILITY)
    # citable_document matched the document to the entity's project.
    verify_project_export_controls(
        session, entity.project_id, user, operation=ProjectPolicyOperation.ASSET_READ_CONTENT
    )
    return document


def _record_citation(
    session: Any,
    entity: Entity,
    property_name: str,
    evidence: PropertyDocumentEvidence,
    user: AuthUser,
) -> None:
    """The ``quotes_from`` citation the entity's citations read returns."""

    record_citations(
        session,
        target_kind=AssetKind.ENTITY,
        target_id=entity.id,
        target_locator={"property": property_name},
        sources=[
            CitationSource(
                kind=AssetKind.DOCUMENT,
                id=evidence.document_id,
                locator=evidence.source_locator,
                edge_type=CITATION_EDGE_TYPE_QUOTES_FROM,
            )
        ],
        emitter=EmitterEnvelope(
            emitter_kind=EMITTER_KIND_USER_DIRECT,
            user_id=parse_actor(user),
            tool_name=_TOOL_NAME,
            extra={"quote": evidence.quote},
        ),
        tenant_id=entity.tenant_id,
    )


__all__ = ["router"]
