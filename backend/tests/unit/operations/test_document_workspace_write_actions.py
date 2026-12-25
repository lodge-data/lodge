from __future__ import annotations

from io import BytesIO

from docx import Document as DocxDocument

from backend.core.agent.document_workspace.write_actions import (
    _docx_text_nodes,
    _edit_docx_with_python_docx,
    _inspect_docx_native,
    _replace_docx_text_nodes,
)


def test_python_docx_text_fallback_appends_paragraphs() -> None:
    doc = DocxDocument()
    doc.add_paragraph("Existing")
    source = BytesIO()
    doc.save(source)

    edited = _edit_docx_with_python_docx(
        source.getvalue(),
        text="New heading\n\nNew body",
        append=True,
    )

    result = DocxDocument(BytesIO(edited))
    paragraphs = [paragraph.text for paragraph in result.paragraphs]
    assert paragraphs == ["Existing", "New heading", "", "New body"]


def test_python_docx_text_fallback_replaces_document_body() -> None:
    doc = DocxDocument()
    doc.add_paragraph("Existing")
    source = BytesIO()
    doc.save(source)

    edited = _edit_docx_with_python_docx(
        source.getvalue(),
        text="Replacement",
        append=False,
    )

    result = DocxDocument(BytesIO(edited))
    assert [paragraph.text for paragraph in result.paragraphs] == ["Replacement"]


def test_python_docx_text_fallback_formats_report_structure() -> None:
    doc = DocxDocument()
    source = BytesIO()
    doc.save(source)

    edited = _edit_docx_with_python_docx(
        source.getvalue(),
        text=(
            "TEST RUN DRAFT - WEEKLY INTERNAL AUDIT REPORT\n"
            "\n"
            "1. Executive Summary\n"
            "This report summarizes the evidence reviewed.\n"
            "- Finding one\n"
            "- Finding two\n"
            "Area | Status | Evidence\n"
            "Controls | Needs review | Source A\n"
        ),
        append=False,
    )

    result = DocxDocument(BytesIO(edited))
    paragraphs = [paragraph for paragraph in result.paragraphs if paragraph.text.strip()]
    assert paragraphs[0].style.name == "Heading 1"
    assert paragraphs[1].style.name == "Heading 1"
    assert any(paragraph.style.name == "List Bullet" for paragraph in paragraphs)
    assert len(result.tables) == 1
    assert result.tables[0].cell(0, 0).text == "Area"
    assert result.tables[0].cell(1, 2).text == "Source A"


def test_native_docx_inspect_exposes_tables_and_placeholders() -> None:
    doc = DocxDocument()
    doc.add_paragraph("Audit Title: xxxxx")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Criteria"
    table.cell(0, 1).text = "What should be in place"
    table.cell(1, 0).text = "{{owner}}"
    table.cell(1, 1).text = "TBD"
    source = BytesIO()
    doc.save(source)

    summary = _inspect_docx_native(source.getvalue())

    assert summary["table_count"] == 1
    assert summary["tables"][0]["preview_rows"][1] == ["{{owner}}", "TBD"]
    assert "Audit Title: xxxxx" in summary["placeholder_candidates"]
    assert "{{owner}}" in summary["placeholder_candidates"]


def test_native_docx_replace_preserves_package_and_replaces_table_text() -> None:
    doc = DocxDocument()
    doc.add_paragraph("Audit Title: xxxxx")
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Responsible person"
    table.cell(0, 1).text = "Who is responsible"
    source = BytesIO()
    doc.save(source)

    edited, counts = _replace_docx_text_nodes(
        source.getvalue(),
        [
            {
                "find_text": "Audit Title: xxxxx",
                "replace_with": "Audit Title: Quarterly Controls Audit",
            },
            {
                "find_text": "Who is responsible",
                "replace_with": "Dana Patel",
            },
        ],
    )

    assert counts["Audit Title: xxxxx"] == 1
    assert counts["Who is responsible"] == 1
    result = DocxDocument(BytesIO(edited))
    assert result.paragraphs[0].text == "Audit Title: Quarterly Controls Audit"
    assert result.tables[0].cell(0, 1).text == "Dana Patel"


def test_native_docx_replace_handles_placeholder_split_across_runs() -> None:
    doc = DocxDocument()
    paragraph = doc.add_paragraph()
    paragraph.add_run("Audit ")
    paragraph.add_run("Title")
    paragraph.add_run(": ")
    paragraph.add_run("xxxxx")
    source = BytesIO()
    doc.save(source)

    edited, counts = _replace_docx_text_nodes(
        source.getvalue(),
        [
            {
                "find_text": "Audit Title: xxxxx",
                "replace_with": "Audit Title: Quarterly Controls Audit",
            },
        ],
    )

    assert counts["Audit Title: xxxxx"] == 1
    result = DocxDocument(BytesIO(edited))
    assert result.paragraphs[0].text == "Audit Title: Quarterly Controls Audit"


def test_native_docx_text_nodes_include_raw_ooxml_text() -> None:
    doc = DocxDocument()
    doc.add_paragraph("Body text")
    source = BytesIO()
    doc.save(source)

    texts = _docx_text_nodes(source.getvalue())

    assert "Body text" in texts
