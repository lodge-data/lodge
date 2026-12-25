from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.config import settings
from backend.core.ingestion.unstructured_pipeline import Chunk, Element, PartitionResult
from backend.models.documents.documents import DocumentChunk, DocumentElement
from backend.models.projects.projects import Project
from backend.modules.asset_graph.assets import document_chunks as document_chunks_module
from backend.modules.asset_graph.assets.document_chunks import (
    DocumentChunksError,
    materialize_document_chunks,
)
from backend.tests.unit.apps.asset_document_chunks_test_helpers import (
    ensure_document_chunks_registered,  # noqa: F401 - imported so pytest registers autouse fixture.
    make_context,
    make_doc,
    seed_chunks,
)

pytestmark = pytest.mark.unit


class TestRematerialize:
    def test_rechunks_existing_text(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Compute reads existing chunks, joins them, re-chunks
        with current settings, replaces the rows."""
        doc = make_doc(db_session, project)
        # Seed two chunks long enough to clear the structured partitioner
        # 80-char quality floor when joined.
        seed_chunks(
            db_session,
            doc,
            [
                "Lorem ipsum dolor sit amet, consectetur adipiscing elit. "
                "Sed do eiusmod tempor incididunt ut labore et dolore.",
                "Ut enim ad minim veniam, quis nostrud exercitation ullamco "
                "laboris nisi ut aliquip ex ea commodo consequat.",
            ],
        )
        original_chunk_ids = set(
            r[0]
            for r in db_session.execute(
                select(DocumentChunk.id).where(col(DocumentChunk.document_id) == doc.id)
            ).all()
        )
        ctx = make_context(db_session, partition_key=str(doc.id))
        result = materialize_document_chunks(context=ctx)
        db_session.commit()

        assert result["document_id"] == str(doc.id)
        # Refetched chunks: at minimum one chunk for short text.
        new_chunks = list(
            db_session.execute(
                select(DocumentChunk).where(col(DocumentChunk.document_id) == doc.id)
            )
            .scalars()
            .all()
        )
        assert len(new_chunks) >= 1
        # Old chunks were replaced (different UUIDs) — the asset
        # is a "rematerialize" semantic, not "append".
        new_ids = {c.id for c in new_chunks}
        assert new_ids.isdisjoint(original_chunk_ids)
        # Document.chunk_count was updated.
        db_session.refresh(doc)
        assert doc.chunk_count == len(new_chunks)

    def test_rematerialized_chunks_inherit_project_tenant(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        tenant_id = uuid.uuid4()
        project.tenant_id = tenant_id
        db_session.add(project)
        db_session.commit()
        doc = make_doc(db_session, project)
        seed_chunks(
            db_session,
            doc,
            [
                "Lorem ipsum dolor sit amet, consectetur adipiscing elit. "
                "Sed do eiusmod tempor incididunt ut labore et dolore.",
                "Ut enim ad minim veniam, quis nostrud exercitation ullamco "
                "laboris nisi ut aliquip ex ea commodo consequat.",
            ],
        )

        ctx = make_context(db_session, partition_key=str(doc.id))
        materialize_document_chunks(context=ctx)
        db_session.commit()

        new_chunks = list(
            db_session.execute(
                select(DocumentChunk).where(col(DocumentChunk.document_id) == doc.id)
            )
            .scalars()
            .all()
        )
        assert len(new_chunks) >= 1
        assert {chunk.tenant_id for chunk in new_chunks} == {tenant_id}

    def test_empty_text_zeros_chunk_count(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """A document with chunks containing only whitespace
        rematerializes to zero chunks + chunk_count=0 (rather
        than crashing or leaving stale chunks)."""
        doc = make_doc(db_session, project)
        seed_chunks(db_session, doc, ["   ", "  \n"])
        ctx = make_context(db_session, partition_key=str(doc.id))
        result = materialize_document_chunks(context=ctx)
        db_session.commit()
        assert result["chunk_count"] == 0
        rows = list(
            db_session.execute(
                select(DocumentChunk).where(col(DocumentChunk.document_id) == doc.id)
            )
            .scalars()
            .all()
        )
        assert rows == []
        db_session.refresh(doc)
        assert doc.chunk_count == 0

    def test_partition_hard_failure_raises(
        self,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """If ``partition_document`` returns ``None`` (hard partition
        failure on previously-validated text), the asset raises
        ``DocumentChunksError`` so the runner records FAILED rather
        than silently writing zero chunks. Plain-text input from the
        DB shouldn't reach this branch in production, but we pin the
        contract so a future refactor can't downgrade None to
        zero-chunk-success."""
        doc = make_doc(db_session, project)
        seed_chunks(
            db_session,
            doc,
            [
                "Lorem ipsum dolor sit amet, consectetur adipiscing elit. "
                "Sed do eiusmod tempor incididunt ut labore et dolore."
            ],
        )
        monkeypatch.setattr(
            document_chunks_module,
            "partition_document",
            lambda *args, **kwargs: None,
        )
        ctx = make_context(db_session, partition_key=str(doc.id))
        with pytest.raises(DocumentChunksError):
            materialize_document_chunks(context=ctx)

    def test_short_text_rematerializes_one_chunk(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Short non-empty text rematerializes when the partitioner accepts it."""
        doc = make_doc(db_session, project)
        accepted_text = (
            "Lorem ipsum dolor sit amet, consectetur adipiscing elit. "
            "Sed do eiusmod tempor incididunt ut labore et dolore."
        )
        seed_chunks(db_session, doc, [accepted_text])
        ctx = make_context(db_session, partition_key=str(doc.id))
        result = materialize_document_chunks(context=ctx)
        db_session.commit()
        assert result["chunk_count"] == 1
        rows = list(
            db_session.execute(
                select(DocumentChunk).where(col(DocumentChunk.document_id) == doc.id)
            )
            .scalars()
            .all()
        )
        assert [row.content for row in rows] == [accepted_text]
        db_session.refresh(doc)
        assert doc.chunk_count == 1

    def test_idempotent_rematerialize(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Running compute twice produces the same chunk content
        + count (deterministic chunk_text). The chunk row UUIDs
        change each time but content + index alignment stays
        stable."""
        doc = make_doc(db_session, project)
        # Seed chunk long enough to clear the structured partitioner's
        # 80-char quality floor on rematerialize.
        seed_chunks(
            db_session,
            doc,
            [
                "Lorem ipsum dolor sit amet, consectetur adipiscing elit. "
                "Sed do eiusmod tempor incididunt ut labore et dolore "
                "magna aliqua. Ut enim ad minim veniam."
            ],
        )
        ctx = make_context(db_session, partition_key=str(doc.id))

        first = materialize_document_chunks(context=ctx)
        db_session.commit()
        first_contents = [
            r[0]
            for r in db_session.execute(
                select(DocumentChunk.content)
                .where(col(DocumentChunk.document_id) == doc.id)
                .order_by(col(DocumentChunk.chunk_index).asc())
            ).all()
        ]

        second = materialize_document_chunks(context=ctx)
        db_session.commit()
        second_contents = [
            r[0]
            for r in db_session.execute(
                select(DocumentChunk.content)
                .where(col(DocumentChunk.document_id) == doc.id)
                .order_by(col(DocumentChunk.chunk_index).asc())
            ).all()
        ]
        assert first["chunk_count"] == second["chunk_count"]
        assert first_contents == second_contents

    def test_rematerialize_replaces_structured_elements(
        self,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        doc = make_doc(db_session, project)
        seed_chunks(
            db_session,
            doc,
            [
                "Lorem ipsum dolor sit amet, consectetur adipiscing elit. "
                "Sed do eiusmod tempor incididunt ut labore et dolore."
            ],
        )
        partitioned = PartitionResult(
            elements=[
                Element(
                    element_id="el-results",
                    index=0,
                    element_type="Title",
                    text="Results",
                    text_as_html=None,
                    parent_element_id=None,
                    section_path=["Results"],
                    page_number=5,
                    metadata_json={},
                )
            ],
            chunks=[
                Chunk(
                    text="Results\n\nStructured rematerialized content.",
                    index=0,
                    token_count=10,
                    metadata_json={
                        "section_path": ["Results"],
                        "element_ids": ["el-results"],
                    },
                )
            ],
            metadata_json={
                "structure_summary": {
                    "parser": "unstructured",
                    "element_count": 1,
                    "chunk_count": 1,
                }
            },
        )
        monkeypatch.setattr(
            document_chunks_module,
            "partition_document",
            lambda *args, **kwargs: partitioned,
        )

        ctx = make_context(db_session, partition_key=str(doc.id))
        result = materialize_document_chunks(context=ctx)
        db_session.commit()

        assert result["element_count"] == 1
        elements = db_session.exec(
            select(DocumentElement).where(DocumentElement.document_id == doc.id)
        ).all()
        assert len(elements) == 1
        assert elements[0].section_path == ["Results"]
        chunks = db_session.exec(
            select(DocumentChunk).where(DocumentChunk.document_id == doc.id)
        ).all()
        assert chunks[0].metadata_json["element_ids"] == ["el-results"]
        db_session.refresh(doc)
        assert doc.extra_metadata["structure"]["element_count"] == 1


class TestSettingsRespected:
    def test_chunk_size_setting_drives_output(
        self,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The whole point of this asset is "config changed → re-
        chunk to match." A smaller chunk_size should produce more
        chunks for the same input text."""
        doc = make_doc(db_session, project)
        # Seed a long-ish text — large enough that a small chunk
        # size produces more chunks than a big one.
        long_text = " ".join(["lorem ipsum dolor sit amet"] * 200)
        seed_chunks(db_session, doc, [long_text])
        ctx = make_context(db_session, partition_key=str(doc.id))

        monkeypatch.setattr(settings, "chunk_size_tokens", 1000)
        materialize_document_chunks(context=ctx)
        db_session.commit()
        big_count = db_session.execute(
            select(DocumentChunk).where(col(DocumentChunk.document_id) == doc.id)
        ).all()

        monkeypatch.setattr(settings, "chunk_size_tokens", 100)
        monkeypatch.setattr(settings, "chunk_overlap_tokens", 20)
        materialize_document_chunks(context=ctx)
        db_session.commit()
        small_count = db_session.execute(
            select(DocumentChunk).where(col(DocumentChunk.document_id) == doc.id)
        ).all()

        # Smaller chunk_size → strictly more chunks. Pins the
        # "config drives behavior" contract.
        assert len(small_count) > len(big_count)


# ---------------------------------------------------------------------
# From-blob path (chunker cutover follow-on to the document-blob persistence work)
# ---------------------------------------------------------------------
