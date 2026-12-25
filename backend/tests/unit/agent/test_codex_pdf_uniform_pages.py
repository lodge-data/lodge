from __future__ import annotations

import io

import pytest
from PIL import Image

from backend.core.ingestion import codex_pdf_extraction as extraction
from backend.core.ingestion.codex_pdf_contract import CodexVisionPolicy


def _png(*, uniform: bool) -> bytes:
    image = Image.new("RGB", (32, 32), color="black")
    if not uniform:
        image.putpixel((16, 16), (255, 255, 255))
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


@pytest.mark.asyncio
async def test_uniform_page_is_preserved_without_a_model_call(monkeypatch) -> None:
    monkeypatch.setattr(
        extraction,
        "_render_pdf_page",
        lambda data, page_number, dpi: _png(uniform=True),
    )

    element = await extraction._transcribe_page(
        data=b"pdf",
        filename="scan.pdf",
        page_number=47,
        page_count=206,
        source_hash="source-hash",
        client=object(),
        model="gpt-5.6-luna",
        provider="chatgpt_codex",
        policy=CodexVisionPolicy(enabled=True, verification="all"),
        should_cancel=None,
    )

    assert element is not None
    assert element.text.startswith("[Page 47: Rendered page is pixel-uniform")
    assert element.metadata_json["uniform_page_detected"] is True
    assert element.metadata_json["needs_review"] is True
    assert element.metadata_json["raw_extraction_response"] is None
    assert element.metadata_json["raw_verification_response"] is None


def test_nonuniform_page_still_requires_model_transcription() -> None:
    element = extraction._uniform_page_element(
        image_bytes=_png(uniform=False),
        image_hash="rendered-hash",
        page_number=47,
        page_count=206,
        source_hash="source-hash",
        model="gpt-5.6-luna",
        provider="chatgpt_codex",
        policy=CodexVisionPolicy(enabled=True),
    )

    assert element is None
