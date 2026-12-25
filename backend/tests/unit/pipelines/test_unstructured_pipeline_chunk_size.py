"""Chunk-size invariant tests for the Unstructured ingestion pipeline."""

from __future__ import annotations

import pytest

from backend.core.ingestion.unstructured_pipeline import partition_and_chunk

pytestmark = pytest.mark.unit


class TestChunkSizeRespected:
    def test_long_doc_splits_into_multiple_chunks(self) -> None:
        text = ("Section heading. " + "A long sentence of narrative content. " * 500).encode(
            "utf-8"
        )
        chunks = partition_and_chunk(text, "text/plain", "long.txt")
        assert chunks is not None
        assert len(chunks) >= 2

    def test_small_chunk_size_respects_unstructured_invariant(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from backend.config import settings

        monkeypatch.setattr(settings, "chunk_size_tokens", 100)
        monkeypatch.setattr(settings, "chunk_overlap_tokens", 20)

        text = ("A long sentence of narrative content. " * 20).encode("utf-8")
        chunks = partition_and_chunk(text, "text/plain", "small.txt")
        assert chunks is not None
        assert len(chunks) >= 1
