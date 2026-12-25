"""PDF fallback tests for the Unstructured ingestion pipeline."""

from __future__ import annotations

import pytest

from backend.core.ingestion.unstructured_pipeline import partition_document
from backend.tests.unit.pipelines.unstructured_pipeline_helpers import pdf_doc

pytestmark = pytest.mark.unit


class TestPdfFallback:
    def test_pdf_falls_back_to_pypdf_when_unstructured_pdf_extra_missing(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def _missing_pdf_extra(*args, **kwargs):  # noqa: ANN001, ANN002, ANN003
            raise ModuleNotFoundError(
                'partition_pdf() is not available. Use: pip install "unstructured[pdf]"'
            )

        import unstructured.partition.auto as auto_mod  # type: ignore[import-not-found]

        monkeypatch.setattr(auto_mod, "partition", _missing_pdf_extra)

        result = partition_document(pdf_doc(), "application/pdf", "../paper.pdf")

        assert result is not None
        assert len(result.elements) == 2
        assert len(result.chunks) == 2
        assert result.elements[0].element_id == "pypdf-page-1"
        assert result.elements[0].page_number == 1
        assert "first page" in result.chunks[0].text
        assert result.chunks[0].metadata_json["chunking_strategy"] == "pypdf_page_text"
        assert result.chunks[0].metadata_json["mapping_status"] == "mapped"
        assert result.chunks[0].metadata_json["page_numbers"] == [1]
        assert result.chunks[1].metadata_json["page_numbers"] == [2]

        structure = result.metadata_json["structure_summary"]
        assert structure["parser"] == "pypdf"
        assert structure["chunking_strategy"] == "pypdf_page_text"
        assert structure["pages"] == [1, 2]

    def test_pypdf_fallback_strips_nul_bytes_from_extracted_text(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import unstructured.partition.auto as auto_mod  # type: ignore[import-not-found]

        def _missing_pdf_extra(*args, **kwargs):  # noqa: ANN001, ANN002, ANN003
            raise ModuleNotFoundError(
                'partition_pdf() is not available. Use: pip install "unstructured[pdf]"'
            )

        monkeypatch.setattr(auto_mod, "partition", _missing_pdf_extra)

        class _FakePage:
            def __init__(self, body: str) -> None:
                self._body = body

            def extract_text(self) -> str:
                return self._body

        class _FakeReader:
            def __init__(self, *args: object, **kwargs: object) -> None:
                self.is_encrypted = False
                self.pages = [
                    _FakePage(
                        "First page narrative text with embedded NUL\x00bytes "
                        "and \x01\x02 other controls that should be scrubbed. "
                        "Plenty of additional content to clear the floor."
                    ),
                    _FakePage("Second page with one\x00clean separator and a tab\there preserved."),
                ]

        import pypdf

        import backend.core.ingestion.pdf_fallback as pdf_fallback_mod

        monkeypatch.setattr(pdf_fallback_mod, "PdfReader", _FakeReader, raising=False)
        monkeypatch.setattr(pypdf, "PdfReader", _FakeReader)

        result = partition_document(b"unused fake", "application/pdf", "nul.pdf")

        assert result is not None, "fallback should have produced a result"
        for element in result.elements:
            assert "\x00" not in element.text, "NUL byte leaked into element"
            assert "\x01" not in element.text and "\x02" not in element.text, "C0 control leaked"
            if "second page" in element.text.lower():
                assert "\t" in element.text
        for chunk in result.chunks:
            assert "\x00" not in chunk.text
