"""Unit tests for the document snapshot recorder."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.versions import (
    DocumentSnapshotError,
    build_document_snapshot,
    latest_version,
    snapshot_document,
)
from backend.modules.versions.snapshots.document import (
    DEFAULT_EXCERPT_CHARS,
    DEFAULT_SAMPLE_CHUNKS,
    MAX_EXCERPT_CHARS,
    MAX_SAMPLE_CHUNKS,
)

pytestmark = pytest.mark.unit


def _seed_document(
    session: Session,
    project: Project,
    *,
    chunks: list[str] | None = None,
    status: str = "complete",
) -> Document:
    doc = Document(
        id=uuid.uuid4(),
        title="Paper",
        source_path="/tmp/paper.pdf",
        mime_type="application/pdf",
        project_id=project.id,
        content_hash="hash-abc",
        chunk_count=len(chunks) if chunks else 0,
        processing_status=status,
        kind="text",
    )
    session.add(doc)
    session.commit()
    session.refresh(doc)
    for i, content in enumerate(chunks or []):
        c = DocumentChunk(
            id=uuid.uuid4(),
            document_id=doc.id,
            chunk_index=i,
            content=content,
            token_count=len(content.split()),
        )
        session.add(c)
    session.commit()
    return doc


class TestBuildDocumentSnapshot:
    def test_captures_metadata_and_chunks(self, db_session: Session, admin_user: User) -> None:
        project = Project(id=uuid.uuid4(), name="P", owner_id=admin_user.id)
        db_session.add(project)
        db_session.commit()
        doc = _seed_document(db_session, project, chunks=["hello world", "second chunk"])
        snap = build_document_snapshot(db_session, doc)
        assert snap["title"] == "Paper"
        assert snap["chunk_count"] == 2
        assert snap["processing_status"] == "complete"
        assert len(snap["chunk_sample"]) == 2
        assert snap["chunk_sample"][0]["chunk_index"] == 0
        assert snap["chunk_sample"][0]["content_excerpt"] == "hello world"
        assert snap["chunk_sample_truncated"] is False

    def test_excerpt_truncation(self, db_session: Session, admin_user: User) -> None:
        project = Project(id=uuid.uuid4(), name="P2", owner_id=admin_user.id)
        db_session.add(project)
        db_session.commit()
        long_body = "x" * 2_000
        doc = _seed_document(db_session, project, chunks=[long_body])
        snap = build_document_snapshot(db_session, doc, excerpt_chars=500)
        assert len(snap["chunk_sample"][0]["content_excerpt"]) == 500
        assert snap["chunk_sample"][0]["excerpt_truncated"] is True

    def test_chunk_sample_truncation_flag(self, db_session: Session, admin_user: User) -> None:
        project = Project(id=uuid.uuid4(), name="P3", owner_id=admin_user.id)
        db_session.add(project)
        db_session.commit()
        doc = _seed_document(db_session, project, chunks=[f"chunk {i}" for i in range(10)])
        snap = build_document_snapshot(db_session, doc, sample_chunks=5)
        assert len(snap["chunk_sample"]) == 5
        assert snap["chunk_sample_truncated"] is True

    def test_bounds_clamped(self, db_session: Session, admin_user: User) -> None:
        project = Project(id=uuid.uuid4(), name="P4", owner_id=admin_user.id)
        db_session.add(project)
        db_session.commit()
        doc = _seed_document(db_session, project)
        # Sample chunks clamped
        snap = build_document_snapshot(db_session, doc, sample_chunks=MAX_SAMPLE_CHUNKS * 10)
        # Excerpt chars clamped
        snap_ec = build_document_snapshot(db_session, doc, excerpt_chars=MAX_EXCERPT_CHARS * 10)
        # Both should not explode; the caps constrain internally.
        assert snap["chunk_count"] == 0
        assert snap_ec["chunk_count"] == 0

    def test_defaults_reasonable(self) -> None:
        # Guard against a surprise tightening of the default
        # caps. The history UI + diff helpers assume these are
        # moderate enough that a single snapshot stays under a
        # few-KB JSONB blob for typical documents.
        assert 10 <= DEFAULT_SAMPLE_CHUNKS <= 500
        assert 100 <= DEFAULT_EXCERPT_CHARS <= 5_000


class TestSnapshotDocument:
    def test_creates_version(self, db_session: Session, admin_user: User) -> None:
        project = Project(id=uuid.uuid4(), name="SD", owner_id=admin_user.id)
        db_session.add(project)
        db_session.commit()
        doc = _seed_document(db_session, project, chunks=["a"])
        v = snapshot_document(db_session, doc.id, label="manual", actor_id=admin_user.id)
        db_session.commit()
        assert v.version_number == 1
        assert v.asset_kind == AssetKind.DOCUMENT.value
        assert v.label == "manual"
        assert latest_version(db_session, AssetKind.DOCUMENT, doc.id).version_number == 1

    def test_missing_document_raises(self, db_session: Session) -> None:
        with pytest.raises(DocumentSnapshotError, match="not found"):
            snapshot_document(db_session, uuid.uuid4())
