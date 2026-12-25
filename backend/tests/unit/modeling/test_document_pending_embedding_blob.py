from __future__ import annotations

import asyncio

import pytest
from sqlmodel import Session

import backend.core.ingestion.pipeline as pipeline_module
from backend.core.ingestion.pipeline import IngestionPipeline
from backend.core.ingestion.unstructured_pipeline import PartitionResult
from backend.models.documents.documents import Document
from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project
from backend.modules.object_storage.local import LocalFilesystemBackend

pytestmark = pytest.mark.unit


def _seed_text() -> bytes:
    return (
        "Lorem ipsum dolor sit amet, consectetur adipiscing elit. Sed do "
        "eiusmod tempor incididunt ut labore et dolore magna aliqua. Ut "
        "enim ad minim veniam, quis nostrud exercitation ullamco laboris."
    ).encode("utf-8")


def _session_factory(db_session: Session):
    class _CtxYielder:
        def __enter__(self) -> Session:
            return db_session

        def __exit__(self, exc_type, exc_value, traceback) -> None:
            if exc_type is not None:
                db_session.rollback()
            else:
                db_session.expire_all()

    return lambda: _CtxYielder()


def _short_lived_session_factory(db_session: Session):
    bind = db_session.get_bind()

    return lambda: Session(bind)


def test_missing_embedder_stores_blob_and_marks_pending_embedding(
    db_session: Session,
    project: Project,
    tmp_path,
) -> None:
    backend = LocalFilesystemBackend(tmp_path)
    pipeline = IngestionPipeline(
        embedder=None,
        vectors=None,
        session_factory=_session_factory(db_session),
        object_storage=backend,
    )
    data = _seed_text()

    result = asyncio.run(
        pipeline.process_file(
            filename="pending.txt",
            data=data,
            mime_type="text/plain",
            project_id=project.id,
        )
    )

    assert result.status == "skipped"
    assert result.error == "pending_embedding"
    assert result.document_id is not None
    doc = db_session.get(Document, result.document_id)
    assert doc is not None
    assert doc.processing_status == "pending_embedding"
    assert doc.processing_error == "Embedding provider not configured"
    assert doc.chunk_count == 0
    assert doc.original_blob_key == f"documents/{project.id}/{doc.id}.bin"
    assert backend.get(doc.original_blob_key) == data


def test_missing_embedder_returns_id_with_short_lived_sessions(
    db_session: Session,
    project: Project,
    tmp_path,
) -> None:
    pipeline = IngestionPipeline(
        embedder=None,
        vectors=None,
        session_factory=_short_lived_session_factory(db_session),
        object_storage=LocalFilesystemBackend(tmp_path),
    )

    result = asyncio.run(
        pipeline.process_file(
            filename="short-lived-pending.txt",
            data=_seed_text(),
            mime_type="text/plain",
            project_id=project.id,
        )
    )

    assert result.status == "skipped"
    assert result.error == "pending_embedding"
    assert result.document_id is not None


def test_empty_partition_returns_id_with_short_lived_sessions(
    db_session: Session,
    project: Project,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Embedder:
        def dimension(self) -> int:
            return 1

        async def available_dimension(self) -> int:
            return 1

    class _Vectors:
        async def ensure_collection(self, _name: str, _dimension: int) -> None:
            return None

    pipeline = IngestionPipeline(
        embedder=_Embedder(),  # type: ignore[arg-type]
        vectors=_Vectors(),  # type: ignore[arg-type]
        session_factory=_short_lived_session_factory(db_session),
        object_storage=LocalFilesystemBackend(tmp_path),
    )
    monkeypatch.setattr(
        pipeline_module,
        "partition_document",
        lambda *_args: PartitionResult(elements=[], chunks=[], metadata_json={}),
    )

    result = asyncio.run(
        pipeline.process_file(
            filename="image-only.pdf",
            data=b"%PDF-1.4 image-only",
            mime_type="application/pdf",
            project_id=project.id,
        )
    )

    assert result.status == "skipped"
    assert result.error == "no_chunks"
    assert result.document_id is not None


def test_spreadsheet_upload_stores_blob_without_text_extraction(
    db_session: Session,
    project: Project,
    tmp_path,
) -> None:
    backend = LocalFilesystemBackend(tmp_path)
    pipeline = IngestionPipeline(
        embedder=None,
        vectors=None,
        session_factory=_session_factory(db_session),
        object_storage=backend,
    )
    data = b"PK\x03\x04fake xlsm bytes"

    result = asyncio.run(
        pipeline.process_file(
            filename="risk_register.xlsm",
            data=data,
            mime_type="application/vnd.ms-excel.sheet.macroEnabled.12",
            project_id=project.id,
        )
    )

    assert result.status == "processed"
    assert result.error is None
    assert result.asset_kind == "file"
    assert result.document_id is None
    assert result.file_id is not None
    file_asset = db_session.get(FileAsset, result.file_id)
    assert file_asset is not None
    assert file_asset.project_id == project.id
    assert file_asset.filename == "risk_register.xlsm"
    assert file_asset.content_type == "application/vnd.ms-excel.sheet.macroEnabled.12"
    assert file_asset.size_bytes == len(data)
    assert file_asset.extra_metadata is not None
    assert file_asset.extra_metadata["data_category"] == "spreadsheets"
    assert file_asset.blob_key == f"files/{project.id}/{file_asset.id}.bin"
    assert backend.get(file_asset.blob_key) == data


def test_spreadsheet_upload_returns_id_with_short_lived_sessions(
    db_session: Session,
    project: Project,
    tmp_path,
) -> None:
    backend = LocalFilesystemBackend(tmp_path)
    pipeline = IngestionPipeline(
        embedder=None,
        vectors=None,
        session_factory=_short_lived_session_factory(db_session),
        object_storage=backend,
    )

    result = asyncio.run(
        pipeline.process_file(
            filename="segregation_of_duties.xlsm",
            data=b"PK\x03\x04fake xlsm bytes",
            mime_type="application/vnd.ms-excel.sheet.macroenabled.12",
            project_id=project.id,
        )
    )

    assert result.status == "processed"
    assert result.asset_kind == "file"
    assert result.file_id is not None
