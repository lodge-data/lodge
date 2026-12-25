"""Unit tests for PDF/DOCX report rendering.

Covers the pure renderers (``render_pdf`` / ``render_docx``), the
markdown block parser, and the filename-sanitizing helper. The
endpoint-level round trip lives in the integration test file.
"""

from __future__ import annotations

import io
import uuid

import pytest
from docx import Document as DocxDocument
from pypdf import PdfReader

from backend.models.documents.reports import Report
from backend.modules.reports.export import (
    _parse_markdown,
    _safe_latin1,
    render_docx,
    render_pdf,
)

pytestmark = pytest.mark.unit


def _fake_lookup(known: dict[tuple[str, str], str]):
    def resolve(kind: str, asset_id: str):
        return known.get((kind, asset_id))

    return resolve


def _pdf_text(pdf_bytes: bytes) -> str:
    """Extract all visible text from a PDF byte stream.

    reportlab compresses content streams, so grepping the raw
    bytes misses Unicode/string content. Round-trip through pypdf
    to get the same text a reader would see.
    """
    reader = PdfReader(io.BytesIO(pdf_bytes))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def _report(
    *,
    title: str = "Findings",
    body: str = "",
    refs: list[dict] | None = None,
) -> Report:
    return Report(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        title=title,
        body_markdown=body,
        asset_refs=refs or [],
    )


class TestMarkdownParser:
    def test_splits_paragraphs_on_blank_lines(self) -> None:
        blocks = _parse_markdown("alpha line 1\nalpha line 2\n\nbeta")
        kinds = [b.kind for b in blocks]
        assert kinds == ["paragraph", "paragraph"]
        assert blocks[0].text == "alpha line 1 alpha line 2"
        assert blocks[1].text == "beta"

    def test_atx_headers(self) -> None:
        blocks = _parse_markdown("# H1\n## H2\n### H3\n#### H4")
        assert [b.level for b in blocks] == [1, 2, 3, 4]
        assert all(b.kind == "heading" for b in blocks)
        assert [b.text for b in blocks] == ["H1", "H2", "H3", "H4"]

    def test_ignores_fifth_level_header(self) -> None:
        # ``##### x`` isn't an ATX-4 header; we stop at 4. Treat
        # as paragraph text so the author's intent isn't silently
        # swallowed.
        blocks = _parse_markdown("##### five hashes")
        assert len(blocks) == 1
        assert blocks[0].kind == "paragraph"

    def test_bullets(self) -> None:
        blocks = _parse_markdown("- first\n- second\n* third")
        assert all(b.kind == "bullet" for b in blocks)
        assert [b.text for b in blocks] == ["first", "second", "third"]

    def test_mixed_document(self) -> None:
        body = "# Heading\n\nIntro paragraph.\n\n- bullet one\n- bullet two\n\nClosing paragraph."
        blocks = _parse_markdown(body)
        assert [b.kind for b in blocks] == [
            "heading",
            "paragraph",
            "bullet",
            "bullet",
            "paragraph",
        ]


class TestSafeLatin1:
    def test_ascii_passthrough(self) -> None:
        assert _safe_latin1("plain ascii") == "plain ascii"

    def test_replaces_non_latin1(self) -> None:
        # Emoji + CJK both fall outside Latin-1.
        assert _safe_latin1("hello 🚀 world") == "hello ? world"
        assert _safe_latin1("日本語") == "???"


class TestRenderPdf:
    def test_produces_valid_pdf_bytes(self) -> None:
        out = render_pdf(
            _report(title="Q1", body="# Section\n\nBody."),
            _fake_lookup({}),
        )
        # PDF files start with the PDF signature.
        assert out.startswith(b"%PDF-")
        # 1 KB is the smallest plausible valid reportlab output;
        # below that something went wrong.
        assert len(out) > 1024

    def test_renders_references_section(self) -> None:
        aid = uuid.uuid4()
        out = render_pdf(
            _report(
                title="Q1",
                body="Intro.",
                refs=[{"kind": "document", "id": str(aid), "label": "Fig 1"}],
            ),
            _fake_lookup({("document", str(aid)): "cited.pdf"}),
        )
        text = _pdf_text(out)
        assert "cited.pdf" in text
        assert "Fig 1" in text
        assert "References" in text

    def test_deleted_ref_renders_placeholder(self) -> None:
        aid = uuid.uuid4()
        out = render_pdf(
            _report(
                title="Q1",
                body="Intro.",
                refs=[{"kind": "document", "id": str(aid)}],
            ),
            _fake_lookup({}),  # asset vanished
        )
        assert "[deleted]" in _pdf_text(out)

    def test_non_latin_does_not_crash(self, monkeypatch) -> None:
        # Force the no-Unicode-font path even on dev machines
        # that have DejaVu installed (otherwise the test
        # silently exercises the Unicode branch and the Latin-1
        # fallback gets no coverage).
        monkeypatch.setattr("backend.modules.reports.export._UNICODE_FONT_PATHS", ())
        monkeypatch.setattr("backend.modules.reports.export._UNICODE_FONT_READY", None)
        out = render_pdf(
            _report(title="Findings", body="日本語 body.\n\n🚀 launch."),
            _fake_lookup({}),
        )
        assert out.startswith(b"%PDF-")

    def test_xml_special_chars_do_not_crash(self) -> None:
        # reportlab's Paragraph parses XML markup. Bare `&` and
        # `<` in user content (asset names, titles, body text)
        # would crash with SAXParseException without escaping;
        # `<font color="red">...` would inject reportlab markup.
        # Verify that all three input surfaces — title, body,
        # asset label/name — round-trip safely AND render
        # literally (no markup interpretation).
        aid = uuid.uuid4()
        out = render_pdf(
            _report(
                title="AT&T quarterly <results>",
                body="Q & A summary.\n\nUse <b>caution</b>.",
                refs=[
                    {
                        "kind": "document",
                        "id": str(aid),
                        "label": "Tab <1> & 2",
                    }
                ],
            ),
            _fake_lookup({("document", str(aid)): "<font color='red'>evil</font>"}),
        )
        text = _pdf_text(out)
        # All literal characters must appear in the rendered PDF —
        # not stripped, not interpreted as markup.
        assert "AT&T" in text
        assert "<results>" in text
        assert "Q & A" in text
        assert "<b>caution</b>" in text
        assert "Tab <1> & 2" in text
        assert "<font color='red'>evil</font>" in text

    def test_code_span_asterisks_do_not_become_italics(self) -> None:
        out = render_pdf(
            _report(
                title="Audit",
                body="Events `project.member.*` and `asset.share.*` stay literal.",
            ),
            _fake_lookup({}),
        )
        text = _pdf_text(out)
        assert "project.member.*" in text
        assert "asset.share.*" in text


class TestRenderDocx:
    def test_produces_valid_docx_bytes(self) -> None:
        out = render_docx(
            _report(title="Q1", body="# Section\n\nBody."),
            _fake_lookup({}),
        )
        # DOCX is a ZIP — starts with "PK\x03\x04".
        assert out.startswith(b"PK\x03\x04")
        # Round-trip: open the bytes and verify title was set.
        reloaded = DocxDocument(io.BytesIO(out))
        texts = [p.text for p in reloaded.paragraphs]
        assert "Q1" in texts

    def test_preserves_unicode(self) -> None:
        # DOCX path must faithfully preserve non-Latin content.
        out = render_docx(
            _report(title="findings", body="日本語 body"),
            _fake_lookup({}),
        )
        reloaded = DocxDocument(io.BytesIO(out))
        paragraphs = [p.text for p in reloaded.paragraphs]
        assert any("日本語" in t for t in paragraphs)

    def test_writes_bullets_and_headings(self) -> None:
        body = "# Head\n\nPara.\n\n- one\n- two"
        out = render_docx(_report(title="t", body=body), _fake_lookup({}))
        reloaded = DocxDocument(io.BytesIO(out))
        # Collect (text, style) so we can assert structure.
        pairs = [(p.text, p.style.name) for p in reloaded.paragraphs if p.text]
        assert ("Head", "Heading 1") in pairs
        assert ("one", "List Bullet") in pairs
        assert ("two", "List Bullet") in pairs


class TestSafeFilename:
    def test_strips_spaces_and_quotes(self) -> None:
        from backend.api.reports import _safe_filename

        assert _safe_filename('Q1 "2026" findings', "pdf") == "Q1_2026_findings.pdf"

    def test_empty_falls_back(self) -> None:
        from backend.api.reports import _safe_filename

        assert _safe_filename("   ", "pdf") == "report.pdf"

    def test_long_title_truncated(self) -> None:
        from backend.api.reports import _safe_filename

        name = _safe_filename("x" * 500, "docx")
        assert name.endswith(".docx")
        assert len(name) <= 100 + len(".docx")
