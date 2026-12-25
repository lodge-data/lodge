"""Security gate tests for the Unstructured ingestion pipeline."""

from __future__ import annotations

import pytest

import backend.core.ingestion.unstructured_pipeline as unstructured_pipeline
from backend.core.ingestion.unstructured_pipeline import (
    partition_and_chunk,
    partition_document,
)

pytestmark = pytest.mark.unit


class TestSecurityGates:
    def test_oversized_input_rejected_before_partition(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(unstructured_pipeline, "_MAX_PARTITION_BYTES", 1024)

        def _explode(*args, **kwargs):  # noqa: ANN001, ANN002, ANN003
            raise AssertionError("partition() should not be called when input is oversized")

        import unstructured.partition.auto as auto_mod  # type: ignore[import-not-found]

        monkeypatch.setattr(auto_mod, "partition", _explode)

        result = partition_and_chunk(b"x" * 4096, "text/plain", "huge.txt")
        assert result == []

    def test_oversized_pdf_rejected_before_fallback(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(unstructured_pipeline, "_MAX_PARTITION_BYTES", 32)

        oversized_pdf = b"%PDF-1.7\n" + (b"x" * 128)
        result = partition_document(oversized_pdf, "application/pdf", "huge.pdf")

        assert result is not None
        assert result.elements == []
        assert result.chunks == []
        assert result.metadata_json == {"skip_reason": "too_large"}

    def test_filename_basename_stripped_before_metadata(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        captured: dict[str, str] = {}

        def _capturing_partition(file, content_type, metadata_filename):  # noqa: ANN001
            captured["metadata_filename"] = metadata_filename
            return []

        import unstructured.partition.auto as auto_mod  # type: ignore[import-not-found]

        monkeypatch.setattr(auto_mod, "partition", _capturing_partition)

        partition_and_chunk(
            b"some text content with enough length to clear the floor " * 5,
            "text/plain",
            "../../etc/passwd",
        )
        assert captured["metadata_filename"] == "passwd"

    def test_chunk_by_title_failure_returns_none(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        class _FakeElement:
            def __init__(self, text: str) -> None:
                self.text = text

        def _fake_partition(file, content_type, metadata_filename):  # noqa: ANN001
            return [_FakeElement("A" * 200) for _ in range(5)]

        def _explode(*args, **kwargs):  # noqa: ANN001, ANN002, ANN003
            raise RuntimeError("simulated chunk_by_title failure")

        import unstructured.chunking.title as title_mod  # type: ignore[import-not-found]
        import unstructured.partition.auto as auto_mod  # type: ignore[import-not-found]

        monkeypatch.setattr(auto_mod, "partition", _fake_partition)
        monkeypatch.setattr(title_mod, "chunk_by_title", _explode)

        result = partition_and_chunk(b"x" * 500, "text/plain", "doc.txt")
        assert result is None
