"""A download disposition exists only behind export admission."""

from __future__ import annotations

import pytest

from backend.modules.permissions.data_access import export_admission
from backend.modules.permissions.data_access.export_admission import (
    ExportReceipt,
    attachment_headers,
    inline_headers,
    inline_viewable,
    personal_document_receipt,
)


def test_a_receipt_cannot_be_forged() -> None:
    with pytest.raises(TypeError):
        ExportReceipt(frozenset())
    with pytest.raises(TypeError):
        ExportReceipt(frozenset(), object())
    with pytest.raises(TypeError):
        attachment_headers(object(), "file.bin")  # type: ignore[arg-type]


def test_attachment_headers_need_an_admitted_receipt() -> None:
    headers = attachment_headers(export_admission._receipt(), 'quarterly "plan".pdf')
    assert headers["Content-Disposition"].startswith("attachment; ")
    assert "filename*=UTF-8''quarterly%20%22plan%22.pdf" in headers["Content-Disposition"]
    assert headers["X-Content-Type-Options"] == "nosniff"


def test_project_documents_never_get_a_personal_receipt() -> None:
    import uuid

    assert isinstance(personal_document_receipt(None), ExportReceipt)
    with pytest.raises(ValueError):
        personal_document_receipt(uuid.uuid4())


@pytest.mark.parametrize(
    ("media_type", "viewable"),
    [
        ("image/png", True),
        ("video/mp4", True),
        ("audio/mpeg", True),
        ("application/pdf", True),
        ("text/plain; charset=utf-8", True),
        ("text/csv", True),
        ("application/json", True),
        ("image/svg+xml", False),
        ("text/html", False),
        ("application/xml", False),
        ("application/octet-stream", False),
        ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", False),
        ("", False),
        (None, False),
    ],
)
def test_only_inert_types_are_viewed_inline(media_type: str | None, viewable: bool) -> None:
    assert inline_viewable(media_type) is viewable
    if viewable:
        assert (
            inline_headers(media_type or "", "f")
            .get("Content-Disposition", "")
            .startswith("inline; ")
        )
    else:
        with pytest.raises(ValueError):
            inline_headers(media_type or "", "f")


def test_inline_views_are_sandboxed_except_pdf() -> None:
    assert "Content-Security-Policy" in inline_headers("image/png", "a.png")
    assert "Content-Security-Policy" not in inline_headers("application/pdf", "a.pdf")
