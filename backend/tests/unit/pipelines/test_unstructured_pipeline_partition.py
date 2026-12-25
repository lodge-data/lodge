"""Basic Unstructured partition and chunk tests."""

from __future__ import annotations

import pytest

from backend.core.ingestion.unstructured_pipeline import Chunk, partition_and_chunk
from backend.tests.unit.pipelines.unstructured_pipeline_helpers import markdown_doc

pytestmark = pytest.mark.unit


class TestPartitionAndChunk:
    def test_returns_chunks_for_plain_text(self) -> None:
        text = (
            "This is a plain text document with enough content to pass "
            "the floor quality filter. It has multiple sentences. The "
            "chunker should produce at least one chunk from this. "
            "Adding some more narrative content to ensure we exceed "
            "the 80 character minimum and produce a meaningful result. "
            "Lorem ipsum dolor sit amet consectetur adipiscing elit."
        ).encode("utf-8")
        chunks = partition_and_chunk(text, "text/plain", "probe.txt")
        assert chunks is not None
        assert len(chunks) >= 1
        for chunk in chunks:
            assert isinstance(chunk, Chunk)
            assert chunk.text.strip()
            assert chunk.token_count > 0

    def test_chunk_indices_are_sequential(self) -> None:
        chunks = partition_and_chunk(markdown_doc(), "text/markdown", "probe.md")
        assert chunks is not None
        for index, chunk in enumerate(chunks):
            assert chunk.index == index

    def test_too_short_rejected(self) -> None:
        result = partition_and_chunk(b"too short", "text/plain", "tiny.txt")
        assert result == []

    def test_empty_bytes_rejected(self) -> None:
        result = partition_and_chunk(b"", "text/plain", "empty.txt")
        assert result == []

    def test_office_xml_internals_rejected(self) -> None:
        text = ("[Content_Types].xml word/document.xml _rels/.rels " + "filler text " * 50).encode(
            "utf-8"
        )
        result = partition_and_chunk(text, "text/plain", "leaked.txt")
        assert result == []

    def test_partition_failure_returns_none(self) -> None:
        garbage = bytes(range(256)) * 4
        result = partition_and_chunk(garbage, "application/octet-stream", "garbage.bin")
        assert not result


class TestChunkShape:
    def test_chunk_text_is_stripped(self) -> None:
        text = (
            "   leading whitespace and trailing whitespace  \n\n" + "More body content. " * 20
        ).encode("utf-8")
        chunks = partition_and_chunk(text, "text/plain", "ws.txt")
        assert chunks is not None
        for chunk in chunks:
            assert chunk.text == chunk.text.strip()

    def test_token_count_positive(self) -> None:
        text = ("Some narrative text. " * 100).encode("utf-8")
        chunks = partition_and_chunk(text, "text/plain", "tokens.txt")
        assert chunks is not None
        for chunk in chunks:
            assert chunk.token_count > 0
