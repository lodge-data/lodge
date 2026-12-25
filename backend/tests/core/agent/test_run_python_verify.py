"""verify_document page counting.

Pins the regression where ``rendered_page_count`` reported the preview
image count — capped at ``_MAX_PREVIEW_PAGES`` — instead of the
document's true rendered length. A live agent padded a memo to 11 pages,
read back "4 pages", and concluded (and told the user) that expansion
was impossible. The count must reflect the full render; previews stay
capped for token bounds.
"""

from __future__ import annotations

from io import BytesIO

import pytest

import backend.core.agent.run_python.verify as verify_module
from backend.core.agent.run_python.verify import verify_document
from backend.core.wopi.pdf_preview import PdfRasterizeError

pytestmark = pytest.mark.unit


def _docx_bytes() -> bytes:
    import docx

    document = docx.Document()
    document.add_heading("Memo", 0)
    document.add_paragraph("Body paragraph.")
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _write_session_docx(tmp_path) -> tuple:
    workdir = tmp_path / "session" / "work"
    outputs = workdir / "outputs"
    outputs.mkdir(parents=True)
    (outputs / "memo.docx").write_bytes(_docx_bytes())
    return workdir, "outputs/memo.docx"


def test_page_count_is_full_render_not_capped_previews(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        verify_module,
        "render_docx_page_images",
        lambda data: (["data:image/png;base64,x"] * 4, 11, None),
    )
    workdir, relative = _write_session_docx(tmp_path)

    result = verify_document(workdir, relative)

    assert result["rendered_page_count"] == 11
    assert "renders as 11 page(s)" in result["_vision_caption"]
    assert "first 4" in result["_vision_caption"]


def test_page_count_matches_previews_for_short_documents(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        verify_module,
        "render_docx_page_images",
        lambda data: (["data:image/png;base64,x"] * 2, 2, None),
    )
    workdir, relative = _write_session_docx(tmp_path)

    result = verify_document(workdir, relative)

    assert result["rendered_page_count"] == 2
    assert "all 2 page(s)" in result["_vision_caption"]


def test_render_helper_falls_back_to_preview_count_when_pdfinfo_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.core.wopi.pdf_preview as pdf_preview
    import backend.core.wopi.uno_client as uno_client

    monkeypatch.setattr(
        uno_client, "convert", lambda data, to_format, from_format="docx": b"%PDF-fake"
    )
    monkeypatch.setattr(
        pdf_preview,
        "rasterize_pdf_pages",
        lambda pdf_bytes, *, dpi, max_pages: ["data:image/png;base64,x"] * 3,
    )

    def _raise(pdf_bytes):
        raise PdfRasterizeError("pdfinfo exploded")

    monkeypatch.setattr(pdf_preview, "pdf_page_count", _raise)

    images, total_pages, note = verify_module.render_docx_page_images(b"docx")

    assert note is None
    assert len(images) == 3
    assert total_pages == 3


def test_renderer_unavailable_reports_zero_pages_and_no_previews(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A zero count keeps the deliver gate closed: tool.py only records a
    verification when rendered_pages > 0, so a failure path that ever
    returned a non-zero default would ship documents the agent never saw."""
    monkeypatch.setattr(
        verify_module,
        "render_docx_page_images",
        lambda data: ([], 0, "document renderer unavailable: test"),
    )
    workdir, relative = _write_session_docx(tmp_path)

    result = verify_document(workdir, relative)

    assert result["rendered_page_count"] == 0
    assert result["render_note"] == "document renderer unavailable: test"
    assert "_vision_images" not in result
    assert "_vision_caption" not in result


def _docx_with_paragraphs(paragraphs: list[str]) -> bytes:
    import docx

    document = docx.Document()
    for text in paragraphs:
        document.add_paragraph(text)
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def test_structure_scan_counts_repeated_long_paragraphs() -> None:
    from backend.core.agent.run_python.verify import scan_docx_structure

    filler = (
        "Extended procedural, evidentiary, and legal analysis regarding the "
        "matter continues to involve complex coordination."
    )
    structure = scan_docx_structure(
        _docx_with_paragraphs(["Intro paragraph with substance."] + [filler] * 10)
    )

    assert structure["repeated_paragraphs"] == 9
    assert filler.startswith(structure["repeated_paragraph_example"][:40])


def test_structure_scan_ignores_repeated_short_headings() -> None:
    from backend.core.agent.run_python.verify import scan_docx_structure

    structure = scan_docx_structure(
        _docx_with_paragraphs(["Exhibit A", "Exhibit A", "Exhibit A", "Body text."])
    )

    assert structure["repeated_paragraphs"] == 0


def test_caption_flags_duplicated_paragraphs(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        verify_module,
        "render_docx_page_images",
        lambda data: (["data:image/png;base64,x"], 1, None),
    )
    filler = (
        "This identical sentence is repeated throughout the document to "
        "inflate its apparent length without substance."
    )
    workdir = tmp_path / "session" / "work"
    outputs = workdir / "outputs"
    outputs.mkdir(parents=True)
    (outputs / "memo.docx").write_bytes(_docx_with_paragraphs([filler] * 6))

    result = verify_document(workdir, "outputs/memo.docx")

    assert "duplicated paragraph(s)" in result["_vision_caption"]
    assert "padding" in result["_vision_caption"]


# --------------------------------------------------------------- pptx


def _pptx_bytes(slides: list[tuple[str | None, str]]) -> bytes:
    """Build a deck. Each (title, body): a None title leaves the slide
    untitled; an empty body leaves the content placeholder blank."""
    from pptx import Presentation

    presentation = Presentation()
    for title, body in slides:
        slide = presentation.slides.add_slide(presentation.slide_layouts[1])
        if title is not None:
            slide.shapes.title.text = title
        if body:
            slide.placeholders[1].text = body
    buffer = BytesIO()
    presentation.save(buffer)
    return buffer.getvalue()


def _write_session_pptx(tmp_path, slides) -> tuple:
    workdir = tmp_path / "session" / "work"
    outputs = workdir / "outputs"
    outputs.mkdir(parents=True)
    (outputs / "deck.pptx").write_bytes(_pptx_bytes(slides))
    return workdir, "outputs/deck.pptx"


def test_verify_document_renders_pptx_slides(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        verify_module,
        "render_pptx_page_images",
        lambda data: (["data:image/png;base64,x"] * 2, 2, None),
    )
    workdir, relative = _write_session_pptx(
        tmp_path, [("Intro", "First point."), ("Detail", "Second point.")]
    )

    result = verify_document(workdir, relative)

    assert result["rendered_page_count"] == 2
    assert result["structure"]["slide_count"] == 2
    assert "2 slide(s)" in result["_vision_caption"]


def test_verify_document_long_pptx_caption_mentions_contact_sheet(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        verify_module,
        "render_pptx_page_images",
        lambda data: (["data:image/png;base64,x"] * 4, 10, None),
    )
    workdir, relative = _write_session_pptx(
        tmp_path, [(f"Slide {i}", "Real slide content.") for i in range(10)]
    )

    result = verify_document(workdir, relative)

    assert result["rendered_page_count"] == 10
    assert "all-slide contact sheet" in result["_vision_caption"]
    assert "leading full-size slide preview" in result["_vision_caption"]


def test_verify_document_rejects_unsupported_suffix(tmp_path) -> None:
    workdir = tmp_path / "session" / "work"
    outputs = workdir / "outputs"
    outputs.mkdir(parents=True)
    (outputs / "notes.txt").write_text("hello", encoding="utf-8")

    result = verify_document(workdir, "outputs/notes.txt")

    assert "error" in result
    assert ".docx" in result["error"] and ".pptx" in result["error"]


def test_scan_pptx_flags_empty_slide_and_placeholder() -> None:
    from backend.core.agent.run_python.verify_pptx import scan_pptx_structure

    structure = scan_pptx_structure(
        _pptx_bytes(
            [
                ("Overview", "Real, specific content for this slide."),
                (None, ""),  # empty + untitled
                ("Next steps", "[insert recommendation here]"),
            ]
        )
    )

    assert structure["slide_count"] == 3
    assert structure["empty_slides"] == 1
    assert structure["slides_without_title"] == 1
    assert structure["leftover_placeholders"] >= 1
    assert structure["looks_unfilled"] is True


def test_scan_pptx_counts_repeated_slides() -> None:
    from backend.core.agent.run_python.verify_pptx import scan_pptx_structure

    filler = (
        "This identical slide body is duplicated across the deck to pad the "
        "slide count without adding any real substance to the presentation."
    )
    structure = scan_pptx_structure(
        _pptx_bytes([(f"Slide {i}", filler) for i in range(3)])
    )

    assert structure["repeated_slides"] == 2
