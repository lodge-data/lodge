"""A parsed document with known pages, for citation and quote-check tests.

Three pages, two chunks. Chunk 0 is page 1 alone; chunk 1 spans pages 2 and 3,
so a citation into it has to be resolved to the right page from the element
text. Page 3 carries a word hyphenated across a line break and a curly quote.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlmodel import Session

from backend.models.documents.documents import Document, DocumentChunk, DocumentElement
from backend.models.projects.projects import Project

PAGE_1 = "Acme Corp is headquartered in Springfield. The board met in March."
PAGE_2_TITLE = "Counsel"
PAGE_2_BODY = "Jane Roe works at Acme Corp as general counsel."
PAGE_3 = "Beacon LLC hired Jane Roe in 2019 after a recog-\nnised “conflict review”."


@dataclass
class PagedDocument:
    document: Document
    chunks: list[DocumentChunk]

    @property
    def id(self) -> uuid.UUID:
        return self.document.id


def make_paged_document(session: Session, project: Project) -> PagedDocument:
    document = Document(
        title="Board minutes",
        source_path=f"/citations/{uuid.uuid4()}.pdf",
        mime_type="application/pdf",
        project_id=project.id,
        tenant_id=project.tenant_id,
        processing_status="complete",
        chunk_count=2,
    )
    session.add(document)
    session.flush()
    elements = [
        (0, "p1-e0", "NarrativeText", PAGE_1, 1),
        (1, "p2-e0", "Title", PAGE_2_TITLE, 2),
        (2, "p2-e1", "NarrativeText", PAGE_2_BODY, 2),
        (3, "p3-e0", "NarrativeText", PAGE_3, 3),
    ]
    for index, element_id, element_type, text, page in elements:
        session.add(
            DocumentElement(
                document_id=document.id,
                element_index=index,
                element_id=element_id,
                element_type=element_type,
                text=text,
                page_number=page,
                tenant_id=project.tenant_id,
            )
        )
    chunks = [
        DocumentChunk(
            document_id=document.id,
            chunk_index=0,
            content=PAGE_1,
            metadata_json={"page_numbers": [1], "element_ids": ["p1-e0"]},
            tenant_id=project.tenant_id,
        ),
        DocumentChunk(
            document_id=document.id,
            chunk_index=1,
            content=f"{PAGE_2_TITLE}\n\n{PAGE_2_BODY}\n\n{PAGE_3}",
            metadata_json={"page_numbers": [2, 3], "element_ids": ["p2-e0", "p2-e1", "p3-e0"]},
            tenant_id=project.tenant_id,
        ),
    ]
    for chunk in chunks:
        session.add(chunk)
    session.commit()
    for chunk in chunks:
        session.refresh(chunk)
    session.refresh(document)
    return PagedDocument(document=document, chunks=chunks)
