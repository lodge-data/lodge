from __future__ import annotations

import io
import json
import uuid
import zipfile

from sqlmodel import Session

from backend.models.assets.edges import EMITTER_KIND_USER_DIRECT, EmitterEnvelope
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.lineage.service import CitationSource, record_citations


def seed_document_with_chunks(
    session: Session, project: Project, title: str, body: str
) -> Document:
    # Production writes carry the project's tenant; export evidence refuses
    # children whose tenant differs from the caller's.
    doc = Document(
        project_id=project.id,
        tenant_id=project.tenant_id,
        title=title,
        source_path=f"/seed/{title}",
        chunk_count=0,
    )
    session.add(doc)
    session.commit()
    session.refresh(doc)
    paragraphs = [paragraph for paragraph in body.split("\n\n") if paragraph.strip()]
    for index, content in enumerate(paragraphs):
        session.add(
            DocumentChunk(
                document_id=doc.id,
                tenant_id=project.tenant_id,
                chunk_index=index,
                content=content,
                token_count=len(content.split()),
            )
        )
    doc.chunk_count = len(paragraphs)
    session.commit()
    session.refresh(doc)
    return doc


def record_document_citation(
    session: Session,
    *,
    citer: Document,
    cited: Document,
    user_id: uuid.UUID,
) -> None:
    record_citations(
        session,
        target_kind=AssetKind.DOCUMENT,
        target_id=citer.id,
        sources=[
            CitationSource(
                kind=AssetKind.DOCUMENT,
                id=cited.id,
                edge_type="cites",
            )
        ],
        emitter=EmitterEnvelope(emitter_kind=EMITTER_KIND_USER_DIRECT, user_id=user_id),
        expected_project_id=citer.project_id,
    )
    session.commit()


def open_bundle(content: bytes) -> tuple[dict, dict[str, bytes]]:
    with zipfile.ZipFile(io.BytesIO(content)) as zip_file:
        files = {name: zip_file.read(name) for name in zip_file.namelist()}
    manifest = json.loads(files.pop("manifest.json").decode("utf-8"))
    return manifest, files
