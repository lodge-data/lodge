from __future__ import annotations

import io


def markdown_doc() -> bytes:
    return (
        "# Section One\n\n"
        "Lorem ipsum dolor sit amet, consectetur adipiscing elit. "
        "Sed do eiusmod tempor incididunt ut labore et dolore magna "
        "aliqua. Ut enim ad minim veniam, quis nostrud exercitation "
        "ullamco laboris nisi ut aliquip ex ea commodo consequat.\n\n"
        "## Subsection A\n\n"
        "Duis aute irure dolor in reprehenderit in voluptate velit "
        "esse cillum dolore eu fugiat nulla pariatur. Excepteur sint "
        "occaecat cupidatat non proident, sunt in culpa qui officia "
        "deserunt mollit anim id est laborum.\n\n"
        "# Section Two\n\n"
        "Distinct heading marks a topic shift. The chunker should "
        "recognize this and produce a separate chunk for the new "
        "section's narrative content.\n"
    ).encode("utf-8")


def pdf_doc() -> bytes:
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer)
    pdf.drawString(
        72,
        720,
        "This first page contains enough research narrative text to pass extraction.",
    )
    pdf.drawString(
        72,
        700,
        "It should be preserved as a page-level element and retrievable chunk.",
    )
    pdf.showPage()
    pdf.drawString(
        72,
        720,
        "This second page confirms page metadata survives the PDF fallback path.",
    )
    pdf.drawString(
        72,
        700,
        "The content is intentionally realistic enough for downstream search tests.",
    )
    pdf.save()
    return buffer.getvalue()


class Metadata:
    def __init__(self, **values) -> None:  # noqa: ANN003
        self._values = values
        for key, value in values.items():
            setattr(self, key, value)

    def to_dict(self) -> dict:
        return dict(self._values)


class Element:
    def __init__(self, *, element_id: str, category: str, text: str, **metadata) -> None:
        self.id = element_id
        self.category = category
        self.text = text
        self.metadata = Metadata(**metadata)
