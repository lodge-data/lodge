from __future__ import annotations

import hashlib

import pytest
from sqlmodel import Session

import backend.modules.document_workspaces.indexing as indexing
from backend.core.ingestion.partition_types import Chunk, PartitionResult
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.projects import Project

pytestmark = pytest.mark.unit


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class _Embedder:
    def dimension(self) -> int:
        return 3

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [[float(index), 0.0, 1.0] for index, _text in enumerate(texts)]


class _Vectors:
    def __init__(self) -> None:
        self.deleted_filters: list[dict] = []
        self.records = []

    async def delete_by_metadata(self, filter_metadata: dict) -> int:
        self.deleted_filters.append(filter_metadata)
        return 0

    async def upsert(self, records: list) -> int:
        self.records.extend(records)
        return len(records)


def _partition_result() -> PartitionResult:
    return PartitionResult(
        elements=[],
        chunks=[
            Chunk(
                text="Draft section one.",
                index=0,
                token_count=4,
                metadata_json={"chunking_strategy": "test_partition"},
            )
        ],
        metadata_json={},
    )


@pytest.mark.asyncio
async def test_reindex_uses_indexed_hash_not_extracted_hash(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    text = "Draft section one."
    workspace = DocumentWorkspace(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Draft",
        materialized_text=text,
        materialized_text_hash=_hash(text),
        materialized_text_indexed_hash=None,
    )
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)
    monkeypatch.setattr(indexing, "partition_workspace_text", lambda *_args: _partition_result())

    vectors = _Vectors()
    outcome = await indexing.reindex_workspace(db_session, _Embedder(), vectors, workspace)

    assert outcome == "reindexed"
    assert len(vectors.records) == 1
    assert vectors.records[0].metadata["workspace_id"] == str(workspace.id)
    assert vectors.records[0].metadata["chunking_strategy"] == "test_partition"
    assert workspace.materialized_text_hash == _hash(text)
    assert workspace.materialized_text_indexed_hash == _hash(text)


@pytest.mark.asyncio
async def test_reindex_skips_when_indexed_hash_matches(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    text = "Already indexed."
    workspace = DocumentWorkspace(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Draft",
        materialized_text=text,
        materialized_text_hash=_hash(text),
        materialized_text_indexed_hash=_hash(text),
    )
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)

    def _fail_partition(*_args):
        raise AssertionError("partition should not run when indexed hash matches")

    monkeypatch.setattr(indexing, "partition_workspace_text", _fail_partition)

    vectors = _Vectors()
    outcome = await indexing.reindex_workspace(db_session, _Embedder(), vectors, workspace)

    assert outcome == "skipped"
    assert vectors.records == []
    assert vectors.deleted_filters == []
