from __future__ import annotations

from types import SimpleNamespace

from PIL import Image

from backend.core.ingestion.pdf_fallback import partition_pdf_with_pypdf
from backend.core.ingestion.pdf_ocr_fallback import (
    PdfOcrResult,
    extract_pdf_page_elements_with_tesseract,
)


def test_ocr_preserves_page_lineage_and_reports_failed_pages(monkeypatch) -> None:
    image = Image.new("RGB", (20, 20), "white")

    def fake_convert(*_args, first_page: int, **_kwargs):
        if first_page == 2:
            raise RuntimeError("bad page")
        return [image]

    def fake_run(*_args, **_kwargs):
        return SimpleNamespace(stdout=b"  visible text\x00  ")

    monkeypatch.setattr("shutil.which", lambda _name: "/usr/local/bin/tesseract")
    monkeypatch.setattr("pdf2image.convert_from_bytes", fake_convert)
    monkeypatch.setattr("subprocess.run", fake_run)

    result = extract_pdf_page_elements_with_tesseract(
        b"pdf",
        "scan.pdf",
        page_count=2,
        scrub_text=lambda value: value.replace("\x00", ""),
    )

    assert result is not None
    assert result.failed_pages == [2]
    assert len(result.elements) == 1
    assert result.elements[0].text == "visible text"
    assert result.elements[0].page_number == 1
    assert result.elements[0].metadata_json == {
        "source": "tesseract_ocr",
        "page_number": 1,
        "page_count": 2,
        "dpi": 200,
    }


def test_ocr_returns_none_when_tesseract_is_unavailable(monkeypatch) -> None:
    monkeypatch.setattr("shutil.which", lambda _name: None)

    assert (
        extract_pdf_page_elements_with_tesseract(
            b"pdf", "scan.pdf", page_count=1, scrub_text=lambda value: value
        )
        is None
    )


def test_pdf_fallback_rejects_partial_ocr(monkeypatch) -> None:
    class BlankPage:
        def extract_text(self) -> str:
            return ""

    class BlankReader:
        is_encrypted = False
        pages = [BlankPage(), BlankPage()]

        def __init__(self, *_args, **_kwargs) -> None:
            pass

    monkeypatch.setattr("pypdf.PdfReader", BlankReader)
    monkeypatch.setattr(
        "backend.core.ingestion.pdf_ocr_fallback.extract_pdf_page_elements_with_tesseract",
        lambda *_args, **_kwargs: PdfOcrResult(elements=[], failed_pages=[2]),
    )

    result = partition_pdf_with_pypdf(
        b"pdf",
        "application/pdf",
        "scan.pdf",
        chunk_size_tokens=1_000,
        chunk_overlap_tokens=100,
        count_tokens=lambda value: len(value),
        quality_filter=lambda *_args: True,
    )

    assert result is None
