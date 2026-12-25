"""Durable page checkpoints for resumable Codex PDF extraction."""

from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlalchemy import delete
from sqlmodel import Session, col, select

from backend.core.ingestion.codex_pdf_contract import (
    CODEX_VISION_PROMPT_VERSION,
    CodexVisionPolicy,
)
from backend.core.ingestion.partition_types import Element
from backend.core.ingestion.pdf_fallback import scrub_pg_unsafe, scrub_pg_unsafe_value
from backend.models.documents.documents import (
    Document,
    DocumentElement,
    document_parent_tenant_id,
)


def load_page_checkpoints(
    *,
    session_factory: Callable[[], Session],
    document_id: uuid.UUID,
    source_hash: str,
    model: str,
    policy: CodexVisionPolicy,
) -> dict[int, Element]:
    with session_factory() as session:
        rows = session.exec(
            select(DocumentElement)
            .where(DocumentElement.document_id == document_id)
            .order_by(col(DocumentElement.page_number))
        ).all()
    checkpoints: dict[int, Element] = {}
    for row in rows:
        metadata = dict(row.metadata_json or {})
        if (
            metadata.get("source") != "codex_vision"
            or metadata.get("source_content_sha256") != source_hash
            or metadata.get("prompt_version") != CODEX_VISION_PROMPT_VERSION
            or metadata.get("model") != model
            or metadata.get("verification") != policy.verification
            or metadata.get("detail") != policy.detail
            or metadata.get("dpi") != policy.dpi
            or row.page_number is None
        ):
            continue
        checkpoints[row.page_number] = Element(
            element_id=row.element_id,
            index=row.element_index,
            element_type=row.element_type,
            text=row.text,
            text_as_html=row.text_as_html,
            parent_element_id=row.parent_element_id,
            section_path=list(row.section_path or []),
            page_number=row.page_number,
            metadata_json=metadata,
        )
    return checkpoints


def save_page_checkpoint(
    *,
    session_factory: Callable[[], Session],
    document_id: uuid.UUID,
    element: Element,
) -> Element:
    safe_element = sanitize_page_element(element)
    with session_factory() as session:
        document = session.get(Document, document_id)
        if document is None:
            raise RuntimeError("Staged document disappeared during extraction")
        tenant_id = document_parent_tenant_id(session, document)
        session.exec(
            delete(DocumentElement).where(
                col(DocumentElement.document_id) == document_id,
                col(DocumentElement.page_number) == safe_element.page_number,
            )
        )
        session.add(
            DocumentElement(
                document_id=document_id,
                element_index=safe_element.index,
                element_id=safe_element.element_id,
                element_type=safe_element.element_type,
                text=safe_element.text,
                text_as_html=safe_element.text_as_html,
                parent_element_id=safe_element.parent_element_id,
                section_path=safe_element.section_path,
                page_number=safe_element.page_number,
                metadata_json=safe_element.metadata_json,
                tenant_id=tenant_id,
            )
        )
        session.commit()
    return safe_element


def sanitize_page_element(element: Element) -> Element:
    """Return a PostgreSQL-safe copy without mutating model evidence in place."""

    return Element(
        element_id=scrub_pg_unsafe(element.element_id),
        index=element.index,
        element_type=scrub_pg_unsafe(element.element_type),
        text=scrub_pg_unsafe(element.text),
        text_as_html=(
            scrub_pg_unsafe(element.text_as_html) if element.text_as_html is not None else None
        ),
        parent_element_id=(
            scrub_pg_unsafe(element.parent_element_id)
            if element.parent_element_id is not None
            else None
        ),
        section_path=[scrub_pg_unsafe(value) for value in element.section_path],
        page_number=element.page_number,
        metadata_json=scrub_pg_unsafe_value(element.metadata_json),
    )


__all__ = ["load_page_checkpoints", "sanitize_page_element", "save_page_checkpoint"]
